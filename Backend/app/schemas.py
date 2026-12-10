"""
Pydantic v2 models shared by the ProtoPilot pipeline and API.

Specs, pins and prices come only from the curated catalogue. A value without a
datasheet source must be `verified=False`; unknown values stay `None`.
"""

from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field, field_validator, model_serializer, model_validator

ProjectType = Literal["irrigation", "water_level_alarm", "motion_light"]
PinKind = Literal[
    "power_in", "power_out", "gnd", "analog_out", "digital_out", "digital_in",
    "gpio", "adc", "pwm", "terminal", "reserved",
]
# bool before int so True stays a bool; lists hold pin names (e.g. strapping_pins)
SpecValue = bool | int | float | str | list[str] | None
CheckStatus = Literal["PASS", "WARN", "FAIL", "UNKNOWN"]
# Optional catalogue columns (schema v3, kept in sync with scripts/sheet_to_catalogue.py)
Tier = Literal["A", "B", "C"]  # A: complete data, auto-selectable; B: partial data, search only
FormFactor = Literal["dev_board", "module", "bare_ic", "passive", "mechanical", "power_module"]
Interface = Literal[
    "analog_sensor", "digital_sensor", "digital_output", "led", "i2c_module", "onewire", "ultrasonic",
    "switched_load", "servo", "power", "passive", "controller", "uart_module", "none",
    "clocked_serial", "motor_driver",
]

SNIPPET_MAX_CHARS = 300
# How far a part or wire can be trusted (design agent):
#   VERIFIED     Tier A part placed by a verified template or interface recipe
#   AI_PROPOSED  catalogue part chosen by the AI; pin names checked against the catalogue and rules run
#   AI_SUGGESTED off-catalogue or partial-data part, or a wire the catalogue cannot check: the user must verify
Provenance = Literal["VERIFIED", "AI_PROPOSED", "AI_SUGGESTED"]


class Requirements(BaseModel):
    """What the user wants to build, extracted from plain English by the LLM."""

    project_type: ProjectType
    controller: Literal["esp32", "arduino_uno"] | None = None
    wifi: bool
    power: Literal["usb", "battery", "adapter"] | None = None
    budget_inr: int | None = Field(default=None, ge=0)
    notes: list[str] = Field(default_factory=list)
    missing_questions: list[str] = Field(default_factory=list)


# extraction methods whose rows have no datasheet page by nature; they may still be marked verified
SOURCELESS_METHODS = {"project_rule", "board_pinout_draft"}


class Spec(BaseModel):
    """One component parameter with its datasheet source (see scripts/sheet_to_catalogue.py)."""

    value: SpecValue
    unit: str | None = None
    condition: str | None = None  # test condition, e.g. "VDD = 3.3 V, 25 °C"
    source_file: str | None = None
    source_page: int | None = Field(default=None, ge=1)  # first page, for links
    page_ref: str | None = None  # page as written in the sheet, e.g. "9-10"
    verified: bool = False
    source_field: str  # original workbook field name before FIELD_MAP renaming
    # provenance from the workbook's specs tab (absent in older catalogues)
    source_quote: str | None = None  # the exact datasheet sentence the value comes from
    extraction_method: str | None = None  # e.g. "pdf_text", "carried_over", "project_rule", "derived" (calculated)
    reviewer_notes: str | None = None

    @model_validator(mode="after")
    def _verified_needs_source(self) -> "Spec":
        if not self.verified:
            return self
        if self.value is None:
            raise ValueError("verified spec needs a value")
        # project rules (forbidden pins, required pins) and board pin lists are reviewed by hand: no PDF page to cite
        if self.extraction_method in SOURCELESS_METHODS:
            return self
        if not self.source_file or (self.source_page is None and not self.page_ref):
            raise ValueError("verified spec needs a value, source_file and a page")
        return self


class Pin(BaseModel):
    name: str
    kind: PinKind
    voltage: float | None = None  # single parsed value; ranges stay None
    description: str | None = None
    voltage_note: str | None = None  # voltage as written, e.g. "5–20 VDC"


class Component(BaseModel):
    """One curated catalogue entry (see Backend/data/components.json)."""

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    name: str
    category: str  # machine slug used by the selector, e.g. "soil_sensor"
    category_label: str | None = None  # human label, e.g. "Microcontroller board"
    manufacturer: str | None = None
    part_number: str | None = None
    price_inr: float | None = Field(default=None, ge=0)
    price_source: str | None = None
    datasheet_file: str | None = None
    specs: dict[str, Spec] = Field(default_factory=dict)
    pins: list[Pin] = Field(default_factory=list)
    wokwi_part: str | None = None
    # optional workbook columns; absent in older catalogues
    subcategory: str | None = None
    family_id: str | None = None
    form_factor: FormFactor | None = None
    tier: Tier = "A"
    capabilities: list[str] = Field(default_factory=list)  # ids from data/capabilities.yaml
    interface: Interface | None = None
    datasheet_url: str | None = None
    i2c_address: str | None = Field(default=None, pattern=r"^0x[0-9a-fA-F]{2}$")
    signal_voltage: float | None = Field(default=None, gt=0)  # logic output level if it differs from supply
    notes: str | None = None
    # "upload": created from an uploaded datasheet (Tier B, unreviewed); never selectable for circuits
    origin: Literal["catalogue", "upload"] = "catalogue"

    @model_validator(mode="after")
    def _check(self) -> "Component":
        if self.price_inr is not None and not self.price_source:
            raise ValueError("price_inr needs a price_source")
        names = [p.name for p in self.pins]
        if len(names) != len(set(names)):
            raise ValueError(f"duplicate pin names in {self.id}")
        return self

    def pin(self, name: str) -> Pin:
        """Return the pin called `name`, or raise KeyError."""
        for p in self.pins:
            if p.name == name:
                return p
        raise KeyError(f"{self.id} has no pin {name!r}")


class ComponentSummary(BaseModel):
    """A catalogue entry as listed by search and the parts tree (no pins or specs)."""

    id: str
    name: str
    category: str
    category_label: str | None = None
    subcategory: str | None = None
    family_id: str | None = None
    part_number: str | None = None
    tier: Tier
    partial_data: bool  # Tier B: shown for reference, never auto-selected
    origin: Literal["catalogue", "upload"] = "catalogue"
    label: str | None = None  # e.g. "uploaded — unreviewed"
    price_inr: float | None = None
    capabilities: list[str] = Field(default_factory=list)
    interface: Interface | None = None
    form_factor: FormFactor | None = None

    @classmethod
    def of(cls, c: "Component") -> "ComponentSummary":
        return cls(id=c.id, name=c.name, category=c.category, category_label=c.category_label,
                   subcategory=c.subcategory, family_id=c.family_id, part_number=c.part_number,
                   tier=c.tier, partial_data=c.tier == "B", price_inr=c.price_inr,
                   capabilities=c.capabilities, interface=c.interface, form_factor=c.form_factor,
                   origin=c.origin, label="uploaded — unreviewed" if c.origin == "upload" else None)


class Citation(BaseModel):
    file: str
    page: int = Field(ge=1)
    text_snippet: str = Field(max_length=SNIPPET_MAX_CHARS)
    source: Literal["curated", "upload"] = "curated"  # "upload": user-uploaded datasheet, unreviewed

    @field_validator("text_snippet", mode="before")
    @classmethod
    def _truncate(cls, v: Any) -> Any:
        if isinstance(v, str) and len(v) > SNIPPET_MAX_CHARS:
            return v[: SNIPPET_MAX_CHARS - 1] + "…"
        return v


class _AgentFields(BaseModel):
    """Leaves the design agent's additive fields out of the output while they are unset, so earlier results
    (Mode A snapshots, stored artifacts and their content hashes) serialise exactly as before."""

    agent_fields: ClassVar[tuple[str, ...]] = ()

    @model_serializer(mode="wrap")
    def _omit_unset_agent_fields(self, handler):
        data = handler(self)
        if isinstance(data, dict):
            for key in self.agent_fields:
                if data.get(key, 0) in (None, []):
                    data.pop(key)
        return data


class SelectedPart(_AgentFields):
    agent_fields: ClassVar[tuple[str, ...]] = ("provenance", "function")

    role: str
    component_id: str
    ref: str | None = None  # schematic reference from the project template, e.g. "U1"
    quantity: int = Field(default=1, ge=1)
    reason: str
    citations: list[Citation] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)  # e.g. supply range unknown, no price
    provenance: Provenance | None = None  # set by the design agent (None for earlier results)
    function: str | None = None  # the plan function this part serves (design agent)


class Connection(_AgentFields):
    agent_fields: ClassVar[tuple[str, ...]] = ("provenance",)

    from_ref: str
    from_pin: str
    to_ref: str
    to_pin: str
    net: str
    unresolved: bool = False  # True: catalogue data could not resolve this wire; a human must check it
    reason: str | None = None  # why it is unresolved (None for normal wires)
    provenance: Provenance | None = None  # set by the design agent (None for earlier results)


class CheckResult(BaseModel):
    rule_id: str
    status: CheckStatus
    components: list[str] = Field(default_factory=list)
    message: str
    fix: str | None = None


class BomLine(BaseModel):
    component_id: str
    name: str
    quantity: int = Field(ge=1)
    unit_price_inr: float | None = None
    line_total_inr: float | None = None
    price_source: str | None = None


class OffCatalogueItem(BaseModel):
    """A part the design needs that the catalogue does not have (always AI_SUGGESTED, price unknown)."""

    ref: str
    function: str
    generic_name: str = Field(max_length=120)
    why_needed: str = Field(max_length=400)
    typical_interface: str | None = Field(default=None, max_length=120)
    buy_search_keywords: list[str] = Field(default_factory=list)
    cautions: list[str] = Field(default_factory=list)
    quantity: int = Field(default=1, ge=1)
    provenance: Provenance = "AI_SUGGESTED"


class PlanFunction(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    capability_hint: str | None = Field(default=None, max_length=60)


class DesignPlan(BaseModel):
    """What the design agent understood (Step A)."""

    project_name: str = Field(default="Custom design", max_length=80)
    goal_summary: str = Field(default="", max_length=300)
    plain_language_restatement: str = Field(default="", max_length=600)
    functions: list[PlanFunction] = Field(default_factory=list, max_length=10)
    behaviour: str = Field(default="", max_length=600)
    power: str = Field(default="", max_length=200)
    environment: str = Field(default="", max_length=120)
    needs_wifi: bool = False
    controller_preference: Literal["esp32", "arduino_uno"] | None = None
    matches_template: ProjectType | None = None
    mains_requested: bool = False  # the user asked for mains wiring: designed as low-voltage DC instead
    safety_note: str | None = Field(default=None, max_length=300)
    assumptions: list[str] = Field(default_factory=list, max_length=12)
    blocking_questions: list[str] = Field(default_factory=list, max_length=2)


class GenerateResponse(_AgentFields):
    agent_fields: ClassVar[tuple[str, ...]] = ("plan", "off_catalogue")

    """Everything the UI shows for one generated project."""

    project_type: ProjectType | None = None
    parts: list[SelectedPart]
    bom: list[BomLine]
    bom_total_inr: float | None = None  # sum of known line prices; None if no price is known
    bom_partial: bool = False  # True when any line has no price, so the total is incomplete
    pin_map: dict[str, str] = Field(default_factory=dict)  # signal net -> controller pin
    wiring: list[Connection]
    checks: list[CheckResult]
    firmware: dict[str, str] = Field(default_factory=dict)  # filename -> content
    wokwi_diagram: dict[str, Any] = Field(default_factory=dict)
    simulation_notes: list[str] = Field(default_factory=list)  # substitutes / omitted parts in Wokwi
    explanation: str = ""
    questions: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)  # budget and catalogue notes
    timings_ms: dict[str, float] = Field(default_factory=dict)
    # NextGen (all optional, so template responses keep every old field unchanged)
    mode: Literal["template", "dynamic", "agent"] = "template"
    design: "HardwareDesign | None" = None  # the design IR (Backend/app/design/models.py)
    firmware_note: str | None = None  # why firmware / Wokwi are empty (dynamic mode)
    unsupported: list[str] = Field(default_factory=list)  # requests no catalogue capability covers
    # design agent (all optional)
    plan: DesignPlan | None = None
    off_catalogue: list[OffCatalogueItem] = Field(default_factory=list)


class CoveredRole(BaseModel):
    role: str
    component_id: str  # the owned part that fills it


class MissingRole(BaseModel):
    role: str
    category: str
    cheapest_option: str  # catalogue id
    cheapest_option_name: str
    price_inr: float | None = None  # None = price not in the catalogue


class ProjectSuggestion(BaseModel):
    """What the user can build from parts they already own (POST /api/suggest-from-inventory)."""

    project_type: ProjectType
    name: str
    can_build: bool
    controller: str  # catalogue id the role check was done against
    covered_roles: list[CoveredRole]
    missing_roles: list[MissingRole]
    extra_cost_inr: float | None = None  # sum of known missing-part prices; None if none is known
    extra_cost_partial: bool = False  # True when a missing part has no price
    requirements: Requirements  # ready to send to POST /api/generate


# Registers HardwareDesign and rebuilds GenerateResponse (imported last: design.models imports this module).
import Backend.app.design.models  # noqa: E402,F401
