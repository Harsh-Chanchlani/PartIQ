"""
Pydantic v2 models shared by the ProtoPilot pipeline and API.

Specs, pins and prices come only from the curated catalogue. A value without a
datasheet source must be `verified=False`; unknown values stay `None`.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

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
]

SNIPPET_MAX_CHARS = 300


class Requirements(BaseModel):
    """What the user wants to build, extracted from plain English by the LLM."""

    project_type: ProjectType
    controller: Literal["esp32", "arduino_uno"] | None = None
    wifi: bool
    power: Literal["usb", "battery", "adapter"] | None = None
    budget_inr: int | None = Field(default=None, ge=0)
    notes: list[str] = Field(default_factory=list)
    missing_questions: list[str] = Field(default_factory=list)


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

    @model_validator(mode="after")
    def _verified_needs_source(self) -> "Spec":
        if self.verified and (
            self.value is None or not self.source_file or (self.source_page is None and not self.page_ref)
        ):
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


class SelectedPart(BaseModel):
    role: str
    component_id: str
    ref: str | None = None  # schematic reference from the project template, e.g. "U1"
    quantity: int = Field(default=1, ge=1)
    reason: str
    citations: list[Citation] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)  # e.g. supply range unknown, no price


class Connection(BaseModel):
    from_ref: str
    from_pin: str
    to_ref: str
    to_pin: str
    net: str
    unresolved: bool = False  # True: catalogue data could not resolve this wire; a human must check it
    reason: str | None = None  # why it is unresolved (None for normal wires)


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


class GenerateResponse(BaseModel):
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
    mode: Literal["template", "dynamic"] = "template"
    design: "HardwareDesign | None" = None  # the design IR (Backend/app/design/models.py)
    firmware_note: str | None = None  # why firmware / Wokwi are empty (dynamic mode)
    unsupported: list[str] = Field(default_factory=list)  # requests no catalogue capability covers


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
