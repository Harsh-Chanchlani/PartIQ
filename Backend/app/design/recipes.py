"""
Interface recipes (Backend/data/recipes/<interface>.yaml): how to wire a part of
one catalogue `interface` to the controller (see data/recipes/README.md).

A recipe expands into `RoleSpec`s and `ConnectionSpec`s, the same objects the
Mode A project templates use, so `circuit.py` resolves both. There is no second
circuit engine.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator

from Backend.app.config import get_settings
from Backend.app.projects import CONTROLLER_ROLE, Condition, ConnectionSpec, RoleSpec, parse_optional_if
from Backend.app.schemas import Interface

SELF = "self"
SUPPLY_TOKEN = "@VSUPPLY"
RAIL_TOKENS = {"vlogic": "@VLOGIC", "5v": "@5V"}
RAIL_NETS = {"vlogic": "VCC_LOGIC", "5v": "VCC_5V"}
ControllerPin = Literal["adc", "gpio_in", "gpio_out", "i2c_bus", "pwm"]
PIN_TOKENS: dict[str, set[str]] = {  # recipe controller pin kind → template tokens it uses
    "adc": {"@ADC"}, "gpio_in": {"@DIN"}, "gpio_out": {"@DOUT"}, "i2c_bus": {"@SDA", "@SCL"}, "pwm": {"@PWM"},
}


class RecipeError(ValueError):
    """A recipe file is missing or invalid."""


class RecipePart(BaseModel):
    """An extra part the recipe needs (resistor, driver, supply …)."""

    component: str | None = None  # a specific catalogue id
    category: str | None = None  # or: cheapest Tier A part of this category
    require: dict[str, bool | int | float] = Field(default_factory=dict)  # spec values a category pick must have
    ref_prefix: str = Field(pattern=r"^[A-Z]+$")
    when: Condition | None = None
    optional_if: str | None = None  # "<part>_has_<spec>", part is a local name
    include_if: Literal["inductive"] | None = None  # only when the main part is an inductive load
    shared: bool = False  # one per design (e.g. the load power supply)
    drives: str | None = None  # "self" or a local part name

    @model_validator(mode="after")
    def _one_source(self) -> "RecipePart":
        if (self.component is None) == (self.category is None):
            raise ValueError("give exactly one of component or category")
        if self.require and self.component:
            raise ValueError("require only applies to category picks")
        return self


class Recipe(BaseModel):
    interface: Interface
    ref_prefix: str = Field(pattern=r"^[A-Z]+$")
    controller_pins: list[ControllerPin]
    supply_rails: list[Literal["vlogic", "5v"]] = Field(default_factory=lambda: ["vlogic"])
    level_shifted: list[Condition] = Field(default_factory=list)
    parts: dict[str, RecipePart] = Field(default_factory=dict)
    connections: list[list[str]]

    @model_validator(mode="after")
    def _check(self) -> "Recipe":
        names = {SELF, CONTROLLER_ROLE, *self.parts}
        for local, part in self.parts.items():
            if local in (SELF, CONTROLLER_ROLE):
                raise ValueError(f"part name {local!r} is reserved")
            if part.drives and part.drives not in names:
                raise ValueError(f"part {local}: drives unknown part {part.drives!r}")
            if part.optional_if and parse_optional_if(part.optional_if)[0] not in self.parts:
                raise ValueError(f"part {local}: optional_if names unknown part")
        tokens = set()
        for line in self.connections:
            spec = ConnectionSpec.model_validate(_substitute(line, "X", "VCC_LOGIC", "vlogic"))
            for end in (spec.a, spec.b):
                if end.role not in names:
                    raise ValueError(f"connection {line}: unknown part {end.role!r}")
                if end.pin.startswith("@") and end.role != CONTROLLER_ROLE:
                    raise ValueError(f"connection {line}: @tokens are only allowed on the controller")
            # an optional pin (X?) may be left out, so it must not claim a controller signal pin
            if any(e.pin.endswith("?") for e in (spec.a, spec.b)) and \
                    any(e.pin in set().union(*PIN_TOKENS.values()) for e in (spec.a, spec.b)):
                raise ValueError(f"connection {line}: an optional pin cannot use a controller signal pin")
            tokens |= {line[0].split(".", 1)[1], line[1].split(".", 1)[1]} & set().union(*PIN_TOKENS.values())
        declared = set().union(*(PIN_TOKENS[k] for k in self.controller_pins)) if self.controller_pins else set()
        if tokens != declared:
            raise ValueError(f"controller_pins {self.controller_pins} do not match the tokens used {sorted(tokens)}")
        return self


def _substitute(line: list[str], role_id_upper: str, supply_net: str, rail: str) -> list[str]:
    out = []
    for i, item in enumerate(line):
        text = str(item)
        if i < 2:
            text = text.replace(SUPPLY_TOKEN, RAIL_TOKENS[rail])
        elif i == 2:
            text = text.replace("{ID}", role_id_upper).replace("{VCC}", supply_net)
        out.append(text)
    return out


def recipes_dir() -> Path:
    return get_settings().data_dir / "recipes"


def load_recipe(interface: str, directory: Path | None = None) -> Recipe:
    """Load and validate `<interface>.yaml`."""
    path = (Path(directory) if directory else recipes_dir()) / f"{interface}.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RecipeError(f"No wiring recipe for interface {interface!r}") from exc
    try:
        recipe = Recipe.model_validate(data)
    except ValidationError as exc:
        raise RecipeError(f"{path.name}: {exc}") from exc
    if recipe.interface != interface:
        raise RecipeError(f"{path.name} declares interface {recipe.interface!r}")
    return recipe


@lru_cache
def get_recipe(interface: str) -> Recipe:
    """Cached recipe from DATA_DIR/recipes."""
    return load_recipe(interface)


def has_recipe(interface: str | None) -> bool:
    """True if a recipe file exists for this interface."""
    return bool(interface) and (recipes_dir() / f"{interface}.yaml").is_file()


def part_role_name(role_id: str, local: str, part: RecipePart) -> str:
    """Global role name of a recipe part: shared parts keep their local name."""
    return local if part.shared else f"{role_id}_{local}"


def expand(recipe: Recipe, role_id: str, rail: str, role_names: dict[str, str]) -> list[ConnectionSpec]:
    """Recipe connections for one role. `role_names` maps local names (self, parts) to global role names;
    parts missing from it are left out (not active for this controller or not needed)."""
    names = {**role_names, CONTROLLER_ROLE: CONTROLLER_ROLE}
    out = []
    for line in recipe.connections:
        a, b, net, *when = _substitute(line, role_id.upper(), RAIL_NETS[rail], rail)
        (ra, pa), (rb, pb) = a.split(".", 1), b.split(".", 1)
        if ra not in names or rb not in names:
            continue
        out.append(ConnectionSpec.model_validate([f"{names[ra]}.{pa}", f"{names[rb]}.{pb}", net, *when]))
    return out


def role_spec(category: str, ref: str, component: str | None = None, when: str | None = None,
              optional_if: str | None = None, drives: str | None = None) -> RoleSpec:
    """A template RoleSpec for an expanded recipe role."""
    return RoleSpec(category=category, ref=ref, component=component, when=when, optional_if=optional_if, drives=drives)
