"""
Project templates (Backend/data/projects/<type>.yaml).

A template names the roles a project needs (by catalogue category) and how the
roles are wired. Connection endpoints are "role.PIN" where PIN is a Pin.name in
components.json, or a controller token:

    @ADC / @DIN / @DOUT   signal pins chosen by pins.assign_pins (one per net)
    @PWM                  a PWM-capable pin (catalogue pin kind or pwm_pins spec)
    @SDA / @SCL           the controller's I2C pins (specs i2c_sda_pin / i2c_scl_pin)
    @VLOGIC / @5V / @GND  controller rails, looked up in the controller's pins

`CircuitTemplate` (roles + connections) is shared with Mode B, which expands
interface recipes (data/recipes/*.yaml) into one; `ProjectTemplate` adds the
project id, firmware and the capabilities the template covers.

A role or connection with `when: logic_3v3 | logic_5v` is used only if the
selected controller's `logic_voltage` spec matches.
"""

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from Backend.app.config import get_settings
from Backend.app.pins import SIGNAL_NEED_TOKENS
from Backend.app.schemas import ProjectType

SIGNAL_TOKENS = SIGNAL_NEED_TOKENS  # token → pin need kind
RAIL_TOKENS = {"@VLOGIC", "@5V", "@GND"}
CONTROLLER_ROLE = "controller"
Condition = Literal["logic_3v3", "logic_5v"]


class TemplateError(ValueError):
    """A project template is missing or invalid."""


class RoleSpec(BaseModel):
    category: str
    ref: str = Field(pattern=r"^[A-Z]+[0-9]+$")  # schematic reference, e.g. U1, R2
    component: str | None = None  # pin a specific catalogue id (e.g. res_220)
    signal: Literal["analog", "digital"] | None = None
    drives: str | None = None  # role this one switches (documentation + checks)
    optional_if: str | None = None  # "<role>_has_<bool spec>", e.g. driver_has_flyback
    when: Condition | None = None


class Endpoint(BaseModel):
    role: str
    pin: str

    @property
    def is_signal_token(self) -> bool:
        return self.pin in SIGNAL_TOKENS

    @property
    def is_rail_token(self) -> bool:
        return self.pin in RAIL_TOKENS

    def __str__(self) -> str:
        return f"{self.role}.{self.pin}"


class ConnectionSpec(BaseModel):
    a: Endpoint
    b: Endpoint
    net: str = Field(pattern=r"^[A-Z0-9_]+$")
    when: Condition | None = None

    @model_validator(mode="before")
    @classmethod
    def _from_list(cls, value: Any) -> Any:
        """Accept the YAML form [role.PIN, role.PIN, NET] or [..., NET, condition]."""
        if isinstance(value, (list, tuple)):
            if len(value) not in (3, 4):
                raise ValueError(f"connection must be [a, b, net] or [a, b, net, when], got {value}")
            data = {"a": _endpoint(value[0]), "b": _endpoint(value[1]), "net": value[2]}
            if len(value) == 4:
                data["when"] = value[3]
            return data
        return value


def _endpoint(text: Any) -> dict:
    role, sep, pin = str(text).partition(".")
    if not sep or not role or not pin:
        raise ValueError(f"endpoint must be 'role.PIN', got {text!r}")
    return {"role": role, "pin": pin}


class CircuitTemplate(BaseModel):
    """Roles and their wiring: what circuit.py resolves into concrete connections."""

    name: str
    roles: dict[str, RoleSpec]
    connections: list[ConnectionSpec]

    @field_validator("roles")
    @classmethod
    def _has_controller(cls, roles: dict[str, RoleSpec]) -> dict[str, RoleSpec]:
        if CONTROLLER_ROLE not in roles:
            raise ValueError("template needs a 'controller' role")
        refs = [r.ref for r in roles.values()]
        if len(refs) != len(set(refs)):
            raise ValueError(f"duplicate refs: {refs}")
        return roles

    @model_validator(mode="after")
    def _check_references(self) -> "ProjectTemplate":
        for name, role in self.roles.items():
            if role.drives and role.drives not in self.roles:
                raise ValueError(f"role {name}: drives unknown role {role.drives!r}")
            if role.optional_if:
                other, _ = parse_optional_if(role.optional_if)
                if other not in self.roles:
                    raise ValueError(f"role {name}: optional_if names unknown role {other!r}")
        for conn in self.connections:
            for end in (conn.a, conn.b):
                if end.role not in self.roles:
                    raise ValueError(f"connection {conn.a}–{conn.b}: unknown role {end.role!r}")
                if end.pin.startswith("@"):
                    if end.role != CONTROLLER_ROLE:
                        raise ValueError(f"{end}: @tokens are only allowed on the controller")
                    if not (end.is_signal_token or end.is_rail_token):
                        raise ValueError(f"{end}: unknown token (use {sorted(SIGNAL_TOKENS) + sorted(RAIL_TOKENS)})")
        kinds: dict[str, str] = {}
        for conn in self.connections:
            for end in (conn.a, conn.b):
                if end.is_signal_token and kinds.setdefault(conn.net, end.pin) != end.pin:
                    raise ValueError(f"net {conn.net} uses two different signal tokens")
        return self


class ProjectTemplate(CircuitTemplate):
    """A verified Mode A project (data/projects/<type>.yaml)."""

    project_type: ProjectType
    firmware_template: str
    firmware_params: dict[str, int | float | str | bool] = Field(default_factory=dict)
    capabilities: list[str] = Field(default_factory=list)  # what it covers, for Mode A/B routing


def parse_optional_if(text: str) -> tuple[str, str]:
    """'driver_has_flyback' → ('driver', 'has_flyback')."""
    match = re.fullmatch(r"([a-z0-9_]+?)_(has_[a-z0-9_]+)", text)
    if not match:
        raise ValueError(f"optional_if must look like '<role>_has_<spec>', got {text!r}")
    return match.group(1), match.group(2)


def projects_dir() -> Path:
    return get_settings().data_dir / "projects"


def load_template(project_type: str, directory: Path | None = None) -> ProjectTemplate:
    """Load and validate `<project_type>.yaml`."""
    path = (Path(directory) if directory else projects_dir()) / f"{project_type}.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TemplateError(f"No template for project type {project_type!r}") from exc
    except yaml.YAMLError as exc:
        raise TemplateError(f"{path.name} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise TemplateError(f"{path.name} must be a YAML mapping")
    data.setdefault("project_type", project_type)
    try:
        return ProjectTemplate.model_validate(data)
    except ValidationError as exc:
        raise TemplateError(f"{path.name}: {exc}") from exc


@lru_cache
def get_template(project_type: str) -> ProjectTemplate:
    """Cached template from DATA_DIR/projects."""
    return load_template(project_type)
