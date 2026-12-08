"""
Hardware design IR: one JSON-serialisable description of a design, shared by
Mode A (template) and Mode B (dynamic) and stored with each project version.

Capabilities must come from data/capabilities.yaml. A role is SELECTED only
with a component id; a design with any role not SELECTED or any unresolved
connection can never be reported as validated (`compute_status`).
"""

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from Backend.app.capabilities import capability_ids
from Backend.app.schemas import CheckResult, Citation, Connection, GenerateResponse, Interface, ProjectType

SCHEMA_VERSION = 1
SLUG = r"^[a-z0-9_]+$"


class DesignStatus(str, Enum):
    DRAFT = "DRAFT"  # created, nothing generated yet
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"  # open questions must be answered first
    NEEDS_HUMAN_REVIEW = "NEEDS_HUMAN_REVIEW"  # a role has no Tier A part or a wire is unresolved
    VALIDATED_WITH_WARNINGS = "VALIDATED_WITH_WARNINGS"  # no FAIL, but WARN or UNKNOWN checks
    GENERATION_READY = "GENERATION_READY"  # every check PASS; no firmware generated (Mode B)
    COMPLETED = "COMPLETED"  # every check PASS and firmware generated (Mode A)
    FAILED = "FAILED"  # a rule check failed: the design must change before it is built


SelectionStatus = Literal["SELECTED", "NO_TIER_A_MATCH", "NEEDS_INPUT"]


def _known_capability(value: str | None) -> str | None:
    if value is not None and value not in capability_ids():
        raise ValueError(f"unknown capability {value!r} (not in data/capabilities.yaml)")
    return value


class FunctionalBlock(BaseModel):
    """One thing the user asked for, e.g. "measure soil moisture"."""

    id: str = Field(pattern=SLUG)
    label: str
    capability: str
    role_id: str | None = None  # the role that provides it (the controller for comm.*)
    notes: list[str] = Field(default_factory=list)

    @field_validator("capability")
    @classmethod
    def _check_capability(cls, value: str | None) -> str | None:
        return _known_capability(value)


class ComponentRole(BaseModel):
    """A slot in the circuit and the catalogue part chosen for it."""

    role_id: str = Field(pattern=SLUG)
    ref: str | None = None  # schematic reference, e.g. "S1"
    capability: str | None = None  # None for helper parts (resistors, drivers) and template roles
    interface: Interface | None = None
    category: str | None = None
    selected_component_id: str | None = None
    candidates: list[str] = Field(default_factory=list)  # Tier A ids, best first
    suggestions: list[str] = Field(default_factory=list)  # Tier B ids (partial data), never auto-selected
    selection_status: SelectionStatus
    evidence: list[Citation] = Field(default_factory=list)

    @field_validator("capability")
    @classmethod
    def _check_capability(cls, value: str | None) -> str | None:
        return _known_capability(value)

    @model_validator(mode="after")
    def _selected_needs_component(self) -> "ComponentRole":
        if (self.selection_status == "SELECTED") != (self.selected_component_id is not None):
            raise ValueError(f"role {self.role_id}: SELECTED if and only if selected_component_id is set")
        return self


class HardwareDesign(BaseModel):
    schema_version: Literal[1] = SCHEMA_VERSION
    project_name: str
    description: str = ""
    mode: Literal["template", "dynamic", "agent"]
    template_id: ProjectType | None = None
    controller_role: str = "controller"
    blocks: list[FunctionalBlock] = Field(default_factory=list)
    roles: list[ComponentRole] = Field(default_factory=list)
    connections: list[Connection] = Field(default_factory=list)
    pin_map: dict[str, str] = Field(default_factory=dict)  # net → controller pin
    unsupported_requirements: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    status: DesignStatus = DesignStatus.DRAFT

    @model_validator(mode="after")
    def _consistent(self) -> "HardwareDesign":
        if (self.mode == "template") != (self.template_id is not None):
            raise ValueError("template_id is required in template mode and must be empty in dynamic mode")
        role_ids = [r.role_id for r in self.roles]
        if len(role_ids) != len(set(role_ids)):
            raise ValueError(f"duplicate role ids: {role_ids}")
        if self.roles and self.controller_role not in role_ids:
            raise ValueError(f"controller_role {self.controller_role!r} is not a role")
        block_ids = [b.id for b in self.blocks]
        if len(block_ids) != len(set(block_ids)):
            raise ValueError(f"duplicate block ids: {block_ids}")
        dangling = [b.id for b in self.blocks if b.role_id is not None and b.role_id not in role_ids]
        if dangling:
            raise ValueError(f"blocks {dangling} point at unknown roles")
        return self

    def role(self, role_id: str) -> ComponentRole:
        """The role with this id, or KeyError."""
        for r in self.roles:
            if r.role_id == role_id:
                return r
        raise KeyError(role_id)


class DecomposedBlock(BaseModel):
    label: str = Field(min_length=1, max_length=120)
    capability: str  # restricted to an enum at runtime by design/decompose.py


class Decomposition(BaseModel):
    """What the LLM extracted from the chat (validated; it never names parts, pins or specs)."""

    project_name: str | None = Field(default=None, max_length=80)
    matches_template: ProjectType | None = None
    blocks: list[DecomposedBlock] = Field(default_factory=list)
    controller_preference: Literal["esp32", "arduino_uno"] | None = None
    wifi: bool = False
    power: Literal["usb", "battery", "adapter"] | None = None
    budget_inr: int | None = Field(default=None, ge=0)
    unsupported: list[str] = Field(default_factory=list)  # wanted, but no capability covers it
    questions: list[str] = Field(default_factory=list)


def compute_status(roles: list[ComponentRole], connections: list[Connection], checks: list[CheckResult],
                   firmware_generated: bool) -> DesignStatus:
    """Status from facts only: review beats FAIL beats warnings; only all-PASS is ready/completed."""
    if any(r.selection_status != "SELECTED" for r in roles) or any(c.unresolved for c in connections) \
            or any(c.rule_id == "R13_unresolved_connections" and c.status == "WARN" for c in checks):
        return DesignStatus.NEEDS_HUMAN_REVIEW
    if any(c.status == "FAIL" for c in checks):
        return DesignStatus.FAILED
    if any(c.status in ("WARN", "UNKNOWN") for c in checks):
        return DesignStatus.VALIDATED_WITH_WARNINGS
    return DesignStatus.COMPLETED if firmware_generated else DesignStatus.GENERATION_READY


# GenerateResponse.design refers to HardwareDesign; resolve it now that it exists.
GenerateResponse.model_rebuild(_types_namespace={"HardwareDesign": HardwareDesign})
