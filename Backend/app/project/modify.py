"""
Change-by-chat: one user message → a validated `ChangeRequest` → new requirements.

Qwen sees only the CURRENT stored requirements and a short design summary (not
the whole chat) and returns one change from a fixed list of kinds. Values are
checked against the catalogue (controllers with a Tier A part, capabilities a
Tier A part offers, the template's firmware parameters). A change that is
unclear or impossible becomes a clarification question; nothing is guessed.

Routing happens again on the new requirements: a Mode A project keeps its
template when the template still covers every capability (e.g. a controller
swap); adding a block the template lacks moves it to Mode B.
"""

import json
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from Backend.app.capabilities import load_capabilities
from Backend.app.catalogue import Catalogue, default_catalogue, selectable
from Backend.app.design.decompose import offered_capabilities, route
from Backend.app.design.models import DecomposedBlock
from Backend.app.llm import LLMClient, get_llm
from Backend.app.projects import get_template
from Backend.app.project.artifacts import StoredRequirements
from Backend.app.schemas import CheckResult, SelectedPart
from Backend.app.selector import controller_ok

DEFAULT_FIXTURE = "modify_replace_controller"
CONTROLLER_KEYS = ("esp32", "arduino_uno")
POWER_OPTIONS = ("usb", "battery", "adapter")
ChangeKind = Literal["replace_controller", "add_block", "remove_block", "set_wifi", "set_power", "set_budget",
                     "rename", "set_parameter", "unclear"]


class ChangeRequest(BaseModel):
    kind: ChangeKind
    target: str | None = Field(default=None, max_length=120)
    value: bool | int | float | str | None = None
    clarification_question: str | None = Field(default=None, max_length=300)


class ComponentChange(BaseModel):
    role: str
    old: str | None  # component id, None if the role is new
    new: str | None  # component id, None if the role was removed


class ChangeImpact(BaseModel):
    requested: ChangeRequest | None = None  # legacy structured change (None for design-agent changes)
    summary: str = ""  # the change in plain English
    changed_requirements: list[str]
    changed_components: list[ComponentChange]
    rebuilt_artifacts: list[str]
    reused_artifacts: list[str]
    new_warnings: list[CheckResult]
    new_failures: list[CheckResult]


class NeedsClarification(ValueError):
    """The change is unclear or not possible with the catalogue; `str(exc)` is the question to ask."""


@dataclass
class ChangeContext:
    controllers: list[str]  # controller keys with a Tier A part
    capabilities: list[str]  # capabilities a Tier A part offers
    parameters: dict  # firmware parameters of the routed template (empty in Mode B)
    catalogue: Catalogue


def change_context(stored: StoredRequirements, catalogue: Catalogue | None = None) -> ChangeContext:
    catalogue = catalogue or default_catalogue()
    tier_a = [c for c in catalogue.by_category("microcontroller") if selectable(c)]
    controllers = [k for k in CONTROLLER_KEYS if any(c.id.startswith(k) for c in tier_a)]
    template_id = route(stored.decomposition)
    params = dict(get_template(template_id).firmware_params) if template_id else {}
    return ChangeContext(controllers, offered_capabilities(catalogue), params, catalogue)


def design_summary(stored: StoredRequirements, parts: list[SelectedPart]) -> dict:
    """What Qwen is told about the current design (no chat history)."""
    dec = stored.decomposition
    template_id = route(dec)
    params = {**(get_template(template_id).firmware_params if template_id else {}), **stored.parameters}
    return {
        "project_name": dec.project_name, "mode": "template" if template_id else "dynamic", "template_id": template_id,
        "controller_preference": dec.controller_preference, "wifi": stored.wifi, "power": dec.power,
        "budget_inr": dec.budget_inr, "blocks": [b.model_dump() for b in dec.blocks],
        "parts": [{"role": p.role, "component_id": p.component_id} for p in parts], "firmware_parameters": params,
    }


def system_prompt(ctx: ChangeContext) -> str:
    labels = {c.id: c.label for c in load_capabilities()}
    caps = ", ".join(f"{c} ({labels.get(c, c)})" for c in ctx.capabilities) or "(none)"
    return f"""You turn ONE change request about an existing electronics design into a structured change.

Kinds and their fields:
- replace_controller: value = one of {list(ctx.controllers)}
- add_block: value = one capability from: {caps}; target = a short label
- remove_block: value = the capability of an existing block
- set_wifi: value = true or false
- set_power: value = one of {list(POWER_OPTIONS)}
- set_budget: value = whole rupees, or null to clear it
- rename: value = the new project name
- set_parameter: target = one of {sorted(ctx.parameters) or '(none in this design)'}; value = a number
- unclear: anything else, or several changes at once; put one short question in clarification_question

Never name parts, pins or specifications. Output ONLY one JSON object matching the schema."""


def interpret(message: str, stored: StoredRequirements, parts: list[SelectedPart], llm: LLMClient | None = None,
              catalogue: Catalogue | None = None, fixture: str = DEFAULT_FIXTURE) -> ChangeRequest:
    """LLM: message + current requirements/design summary → ChangeRequest (enum kinds, structured output)."""
    ctx = change_context(stored, catalogue)
    user = f"CURRENT DESIGN:\n{json.dumps(design_summary(stored, parts), ensure_ascii=False)}\n\nCHANGE REQUEST:\n{message}"
    return (llm or get_llm()).chat_json(system_prompt(ctx), user, ChangeRequest, fixture=fixture, structured=True)


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false", "on", "off", "yes", "no"):
        return value.strip().lower() in ("true", "on", "yes")
    raise NeedsClarification("Should Wi-Fi be on or off?")


def apply_change(stored: StoredRequirements, change: ChangeRequest, ctx: ChangeContext) -> StoredRequirements:
    """New requirements with `change` applied (pure). Raises NeedsClarification instead of guessing."""
    dec = stored.decomposition
    blocks = list(dec.blocks)
    update: dict = {}
    parameters = dict(stored.parameters)
    kind, value = change.kind, change.value

    if kind == "unclear":
        raise NeedsClarification(change.clarification_question or "Could you say exactly what you want to change?")
    if kind == "replace_controller":
        if value not in ctx.controllers:
            raise NeedsClarification(f"Which controller should I use? I can use: {', '.join(ctx.controllers)}.")
        bluetooth = any(b.capability == "comm.bluetooth" for b in blocks)
        ok = [c for c in ctx.catalogue.by_category("microcontroller") if selectable(c)
              and controller_ok(c, value, stored.wifi) and (not bluetooth or "comm.bluetooth" in c.capabilities)]
        if not ok:
            needs = " and ".join(filter(None, ["Wi-Fi" if stored.wifi else None, "Bluetooth" if bluetooth else None]))
            raise NeedsClarification(f"No {value} in the catalogue has {needs}. Should I turn {needs} off first?")
        update["controller_preference"] = value
    elif kind == "add_block":
        if value not in ctx.capabilities:
            raise NeedsClarification("I can't add that: no catalogue part offers it. Available: "
                                     + ", ".join(ctx.capabilities) + ".")
        labels = {c.id: c.label for c in load_capabilities()}
        blocks.append(DecomposedBlock(label=change.target or labels.get(value, value), capability=value))
        if value == "comm.wifi":
            update["wifi"] = True
    elif kind == "remove_block":
        match = next((b for b in blocks if b.capability == value), None) or next(
            (b for b in blocks if change.target and b.label.lower() == change.target.lower()), None)
        if match is None:
            raise NeedsClarification("Which part of the design should I remove? Current blocks: "
                                     + ", ".join(b.label for b in blocks) + ".")
        blocks.remove(match)
        if match.capability == "comm.wifi" and not any(b.capability == "comm.wifi" for b in blocks):
            update["wifi"] = False
    elif kind == "set_wifi":
        wifi = _as_bool(value)
        update["wifi"] = wifi
        blocks = [b for b in blocks if b.capability != "comm.wifi"]
        if wifi:
            blocks.append(DecomposedBlock(label="Wi-Fi", capability="comm.wifi"))
    elif kind == "set_power":
        if value not in POWER_OPTIONS:
            raise NeedsClarification(f"How will it be powered: {', '.join(POWER_OPTIONS)}?")
        update["power"] = value
    elif kind == "set_budget":
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0):
            raise NeedsClarification("What budget in rupees should I use?")
        update["budget_inr"] = None if value is None else int(value)
    elif kind == "rename":
        name = str(value or "").strip()
        if not name or len(name) > 80:
            raise NeedsClarification("What should the project be called (up to 80 characters)?")
        update["project_name"] = name
    elif kind == "set_parameter":
        if change.target not in ctx.parameters:
            known = ", ".join(sorted(ctx.parameters)) or "none (only template projects have firmware parameters)"
            raise NeedsClarification(f"Which setting should I change? Available: {known}.")
        original = ctx.parameters[change.target]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise NeedsClarification(f"What value should {change.target} have (a number)?")
        if isinstance(original, int) and not float(value).is_integer():
            raise NeedsClarification(f"{change.target} must be a whole number.")
        parameters[change.target] = int(value) if isinstance(original, int) else float(value)

    new_dec = dec.model_copy(update={**update, "blocks": blocks})
    return stored.model_copy(update={"decomposition": new_dec, "parameters": parameters})


def changed_requirements(old: StoredRequirements, new: StoredRequirements) -> list[str]:
    """Dotted names of requirement fields that differ (e.g. "decomposition.controller_preference")."""
    a, b = old.model_dump(mode="json"), new.model_dump(mode="json")
    changed = [f"decomposition.{k}" for k in a["decomposition"] if a["decomposition"][k] != b["decomposition"].get(k)]
    changed += [f"parameters.{k}" for k in sorted(set(a["parameters"]) | set(b["parameters"]))
                if a["parameters"].get(k) != b["parameters"].get(k)]
    return changed + (["description"] if a["description"] != b["description"] else [])


def component_changes(old: list[SelectedPart], new: list[SelectedPart]) -> list[ComponentChange]:
    before, after = {p.role: p.component_id for p in old}, {p.role: p.component_id for p in new}
    roles = list(before) + [r for r in after if r not in before]
    return [ComponentChange(role=r, old=before.get(r), new=after.get(r)) for r in roles if before.get(r) != after.get(r)]


def new_checks(old: list[CheckResult], new: list[CheckResult], status: str) -> list[CheckResult]:
    """Checks with `status` in `new` that were not in `old` (same rule, parts and message)."""
    seen = {(c.rule_id, tuple(c.components), c.message) for c in old if c.status == status}
    return [c for c in new if c.status == status and (c.rule_id, tuple(c.components), c.message) not in seen]
