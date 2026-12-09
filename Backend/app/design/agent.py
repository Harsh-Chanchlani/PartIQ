"""
Design agent: plain-language request → a labelled design (replaces the one-shot Mode B decomposition).

Step A  Understand    think → structured DesignPlan (functions, behaviour, power, assumptions, ≤2 blocking questions)
Step B  Choose parts  think with the catalogue pack → structured picks (catalogue id validated, or off-catalogue)
Step C  Wiring        Tier A parts with an interface recipe: existing recipes + pins.py (deterministic, VERIFIED).
                      Everything else: Qwen proposes wires using ONLY the pin names it is given; every pin name is
                      validated, controller pins are re-checked with pins.py (forbidden / strapping / ADC2 with
                      Wi-Fi / input-only / double use) and reassigned deterministically. Off-catalogue parts may get
                      generic wiring (AI_SUGGESTED).
Step D  Check/revise  the 13 rules run as ADVISORY checks; on FAIL, Qwen revises parts (max 2 rounds, time budget).
Step E  Labels        every part and wire: VERIFIED | AI_PROPOSED | AI_SUGGESTED. Status COMPLETED only if nothing is
                      AI_SUGGESTED or unresolved and no rule FAILs; otherwise NEEDS_HUMAN_REVIEW (still saved).

An exact template match (Mode A) still runs the verified template pipeline unchanged.

The agent's decisions are stored as `AgentState` (in the version's requirements). `assemble()` turns a state into
the full result deterministically (except the explanation), so artifact input hashes keep working: a change
re-runs only the steps it affects and unchanged artifacts are reused.

Guardrails: low-voltage DC only (mains requests become a DC design plus a safety note); no numeric spec is ever
taken from the model as catalogue data (off-catalogue parts carry no specs); every model reply is schema-validated;
no model output is executed.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Literal, Optional

from pydantic import BaseModel, Field, create_model

from Backend.app import cancel
from Backend.app.bom import build_bom
from Backend.app.catalogue import Catalogue, default_catalogue, selectable
from Backend.app.circuit import _known_pins, build_circuit, pin_needs
from Backend.app.config import get_settings
from Backend.app.design.catalogue_pack import catalogue_pack
from Backend.app.design.dynamic import FIRMWARE_NOTE, WOKWI_NOTE, _Builder, _Role
from Backend.app.design.models import ComponentRole, Decomposition, DesignStatus, HardwareDesign
from Backend.app.design.recipes import has_recipe
from Backend.app.design.tools import ToolBox, think_with_tools
from Backend.app.explain import ExplanationCache, _llm_text, build_dynamic_facts, fallback_dynamic_explanation
from Backend.app.llm import LLMClient, LLMError, get_llm
from Backend.app.pins import PinCapabilities, rail_pin
from Backend.app.projects import CONTROLLER_ROLE
from Backend.app.requirements import format_history
from Backend.app.rules import run_checks
from Backend.app.schemas import (
    BomLine,
    Component,
    Connection,
    DesignPlan,
    GenerateResponse,
    OffCatalogueItem,
    ProjectType,
    SelectedPart,
)

log = logging.getLogger(__name__)

TEMPLATE_IDS: tuple[ProjectType, ...] = ("irrigation", "water_level_alarm", "motion_light")
POWER_CATEGORIES = ("power_supply", "battery")
CONTROLLER_KEY, POWER_KEY = "controller", "power"
SignalRole = Literal["digital_in", "digital_out", "analog_in", "pwm", "power", "ground"]
MAINS = re.compile(r"\b(230|240|220|110|120)\s*v(ac)?\b|\bmains\b|wall (socket|plug|outlet)|\bac (fan|bulb|light|motor|"
                   r"pump|supply|power)\b|ceiling fan|tube ?light|\b(geyser|heater|cooler|ac\b)", re.IGNORECASE)
SAFETY_NOTE = ("I can't design mains (AC) wiring: it can kill. I designed a low-voltage DC version instead; "
               "to control a mains appliance, use a certified smart plug or ask a qualified electrician.")
REF_PREFIX = {"microcontroller": "U", "resistor": "R", "led": "D", "diode": "D", "mosfet": "Q", "relay_module": "K",
              "buzzer": "BZ", "pump": "M", "power_supply": "PS", "battery": "BT", "breadboard": "BB"}

FEW_SHOT = """Examples (informal, Hinglish and simple English are all fine to understand):
1. "make an agricultural bird scarer that works on motion and runs on battery" →
   functions: detect motion near the crop; make a loud scaring sound; flash a light. Behaviour: when motion is
   detected, sound the buzzer for ~5 s and flash the LED. Power: battery. Environment: outdoor (needs a weatherproof box).
2. "dustbin jo haath paas aane pe apna lid khole" (dustbin that opens its lid when a hand comes near) →
   functions: detect a hand at close range; move the lid. Behaviour: hand within ~15 cm → open lid, wait 3 s, close.
3. "remind me to water my plants" → functions: measure soil moisture; remind the user (buzzer and/or LED).
   Phone notification only if the user mentions a phone or app.
4. "door alarm bana do" → functions: detect the door opening (e.g. a reed switch or distance sensor); sound an alarm.
5. "fan that turns on when hot" → functions: measure temperature; switch a small 5 V DC fan. A mains (230 V) fan is
   not allowed: design the DC version and set mains_requested only if the user clearly asked for a mains fan."""


class AgentTimeout(Exception):
    pass


class Budget:
    """Wall-clock budget for one agent run (thinking and revisions are skipped when it runs low)."""

    def __init__(self, seconds: float | None = None):
        self.seconds = seconds if seconds is not None else get_settings().agent_budget_seconds
        self.start = time.monotonic()

    @property
    def remaining(self) -> float:
        return self.seconds - (time.monotonic() - self.start)

    def can(self, needed: float) -> bool:
        cancel.check()  # every step asks the budget first, so a stopped request ends at the next step
        return self.remaining >= needed

    def timeout(self, floor: float = 30.0) -> float:
        """Per-call timeout: what is left of the budget, but never below `floor` (a design must still finish)."""
        cancel.check()
        return max(floor, min(get_settings().llm_timeout_seconds, self.remaining))


# ── stored state ─────────────────────────────────────────────────────────────
class OffCatalogueSpec(BaseModel):
    generic_name: str = Field(max_length=120)
    why_needed: str = Field(default="", max_length=400)
    typical_interface: str | None = Field(default=None, max_length=120)
    buy_search_keywords: list[str] = Field(default_factory=list, max_length=6)
    cautions: list[str] = Field(default_factory=list, max_length=6)


class AgentPart(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9_]+$")
    function: str
    kind: Literal["catalogue", "off_catalogue"]
    component_id: str | None = None
    quantity: int = Field(default=1, ge=1, le=50)
    reason: str = ""
    alternatives: list[str] = Field(default_factory=list)
    off: OffCatalogueSpec | None = None


class WireProposal(BaseModel):
    a: str  # part key ("controller", "power" or a part key)
    a_pin: str = Field(max_length=40)
    b: str
    b_pin: str = Field(max_length=40)
    net: str = Field(max_length=40)
    signal: SignalRole | None = None  # what the wire is for, seen from the controller


class AgentState(BaseModel):
    """Everything the agent decided; `assemble()` rebuilds the design from it deterministically."""

    plan: DesignPlan
    template_id: ProjectType | None = None
    controller_id: str | None = None
    controller_reason: str = ""
    parts: list[AgentPart] = Field(default_factory=list)  # includes the power source (key "power")
    wires: list[WireProposal] = Field(default_factory=list)  # model-proposed wires (non-recipe parts)
    wired_keys: list[str] = Field(default_factory=list)  # parts whose wiring has been proposed (reused on change)
    notes: list[str] = Field(default_factory=list)  # revision and pin-fix notes
    review_notes: list[str] = Field(default_factory=list)  # datasheet-vs-catalogue conflicts (need human review)


# ── helpers ──────────────────────────────────────────────────────────────────
def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")[:32] or "part"


def _unique(base: str, taken: set[str]) -> str:
    name, n = base, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    taken.add(name)
    return name


def _num(component: Component, *names: str) -> float | None:
    for name in names:
        spec = component.specs.get(name)
        value = spec.value if spec else None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def _notes(text: str, limit: int = 3000) -> str:
    return text[-limit:] if len(text) > limit else text


def is_mains_request(text: str) -> bool:
    return bool(MAINS.search(text or ""))


def power_option(plan: DesignPlan) -> Literal["usb", "battery", "adapter"] | None:
    text = plan.power.lower()
    if "batt" in text or "cell" in text or "solar" in text:
        return "battery"
    if "usb" in text:
        return "usb"
    if "adapter" in text or "supply" in text or "plug" in text:
        return "adapter"
    return None


def decomposition_of(state: AgentState) -> Decomposition:
    """The Decomposition stored next to the state (and used to run a matching template)."""
    plan = state.plan
    return Decomposition(project_name=plan.project_name[:80] or None, matches_template=state.template_id,
                         wifi=plan.needs_wifi, power=power_option(plan),
                         controller_preference=plan.controller_preference)


def _controllers(catalogue: Catalogue) -> list[Component]:
    return [c for c in catalogue.by_category("microcontroller") if c.origin == "catalogue"]


def _powers(catalogue: Catalogue) -> list[Component]:
    return [c for cat in POWER_CATEGORIES for c in catalogue.by_category(cat) if c.origin == "catalogue"]


def _analyse(llm: LLMClient, system: str, user: str, fixture: str, budget: Budget, tools: "ToolBox | None",
             step: str, needed: float = 45) -> str:
    """The thinking part of a step: with lookup tools when a ToolBox is given, plain thinking otherwise.
    Returns notes for the following JSON step ("" if skipped or the model failed)."""
    if not budget.can(needed):
        return ""
    try:
        if tools is not None:
            notes = think_with_tools(llm, system, user, tools, step, budget, fixture,
                                     max_tokens=get_settings().agent_think_max_tokens)
            evidence = tools.evidence(step)
            return notes + (f"\n\nLOOKUPS:\n{evidence}" if evidence else "")
        return llm.think(system, user, fixture=fixture, max_tokens=get_settings().agent_think_max_tokens,
                         timeout=budget.timeout()).text
    except LLMError as exc:
        log.warning("%s thinking skipped: %s", step, exc)
        return ""


# ── Step A: understand ───────────────────────────────────────────────────────
PLAN_SYSTEM = f"""You are an electronics design assistant for students building small low-voltage DC projects
(microcontroller, sensors, LEDs, buzzers, small motors, batteries or 5 V adapters).

Understand what the user wants and plan the design. Think like an engineer:
- Split the idea into functions (one per thing the device must sense, do or show). Include supporting functions
  only when they are real needs (e.g. "switch the pump" for a motor).
- Describe the behaviour in one or two concrete sentences (what triggers what, for how long).
- Decide power (battery / USB / 5 V adapter) and environment (indoor / outdoor) from the request; if not stated,
  choose a sensible default and record it in assumptions.
- Ask a blocking question ONLY if the design truly cannot be made without the answer (at most 2). Otherwise
  assume and record the assumption. Never ask about budget, colours or names.
- matches_template: set it only if the request is essentially exactly one of these verified projects:
  irrigation (water a plant automatically when soil is dry, with a pump), water_level_alarm (alarm when a tank's
  water level is high/low), motion_light (turn on a light when someone moves). Otherwise null.
- Mains: low-voltage DC only. If the user asks to wire mains (230 V / 110 V AC appliances, wall sockets),
  set mains_requested=true, design the closest low-voltage DC version and explain in safety_note.
- needs_wifi only for phone/app/internet/remote features. controller_preference only if the user names one.

{FEW_SHOT}"""


def understand(message: str, history: list[dict] | None = None, llm: LLMClient | None = None,
               budget: Budget | None = None, no_questions: bool = False, tools: ToolBox | None = None) -> DesignPlan:
    """Step A: request (+ chat so far) → DesignPlan."""
    llm, budget = llm or get_llm(), budget or Budget()
    transcript = format_history(history or [])
    user = (f"CONVERSATION SO FAR:\n{transcript}\n\n" if transcript else "") + f"REQUEST:\n{message}"
    if no_questions:
        user += "\n\nDo not ask any blocking question: assume and record the assumptions."
    analysis = _analyse(llm, PLAN_SYSTEM, user + "\n\nThink it through, then summarise your plan in plain text.",
                        "agent_plan_think", budget, tools, "plan")
    prompt = user + (f"\n\nYOUR ANALYSIS:\n{_notes(analysis)}" if analysis else "")
    plan = llm.structured(PLAN_SYSTEM, prompt + "\n\nNow output the plan as JSON.", DesignPlan, fixture="agent_plan",
                          timeout=budget.timeout())
    return _guard_plan(plan, message, no_questions)


def _guard_plan(plan: DesignPlan, message: str, no_questions: bool) -> DesignPlan:
    update: dict = {}
    if is_mains_request(message) or plan.mains_requested:
        update["mains_requested"] = True
        update["safety_note"] = plan.safety_note or SAFETY_NOTE
        update["matches_template"] = None
    if no_questions and plan.blocking_questions:
        update["assumptions"] = [*plan.assumptions, *(f"Assumed an answer to: {q}" for q in plan.blocking_questions)]
        update["blocking_questions"] = []
    if not plan.functions:
        update["blocking_questions"] = plan.blocking_questions or ["What should the device do?"]
    return plan.model_copy(update=update) if update else plan


REVISE_PLAN_SYSTEM = PLAN_SYSTEM + """

You are changing an EXISTING plan. Apply the user's change and keep everything else as it is
(same project name unless asked, same functions unless the change adds, removes or alters them)."""


def revise_plan(state: AgentState, instruction: str, llm: LLMClient | None = None,
                budget: Budget | None = None, tools: ToolBox | None = None) -> DesignPlan:
    """Step A for a change: current plan + instruction → updated plan (no blocking questions)."""
    llm, budget = llm or get_llm(), budget or Budget()
    user = (f"CURRENT PLAN:\n{state.plan.model_dump_json()}\n\nCURRENT PARTS:\n{_parts_summary(state)}\n\n"
            f"CHANGE:\n{instruction}")
    analysis = _analyse(llm, REVISE_PLAN_SYSTEM, user + "\n\nThink about what must change, then summarise.",
                        "agent_plan_think", budget, tools, "revise_plan", needed=50)
    prompt = user + (f"\n\nYOUR ANALYSIS:\n{_notes(analysis)}" if analysis else "")
    plan = llm.structured(REVISE_PLAN_SYSTEM, prompt + "\n\nOutput the full updated plan as JSON.", DesignPlan,
                          fixture="agent_plan_revised", timeout=budget.timeout())
    return _guard_plan(plan, instruction, no_questions=True)


# ── Step B: choose parts ─────────────────────────────────────────────────────
PARTS_SYSTEM = """You choose parts for a low-voltage DC electronics design from a catalogue.

Rules:
- Prefer catalogue parts: tier A (complete data) first, then tier B / U (partial or unreviewed data).
  Use "off_catalogue" only when no catalogue part can do the function; then describe a generic part
  (generic_name, why_needed, typical_interface, 3-5 buy_search_keywords, cautions). Never give numeric specs for
  off-catalogue parts as facts.
- component_id must be an id from the catalogue table, exactly as written.
- Choose the controller and the power source from the catalogue and justify them against the power and
  connectivity needs (e.g. Wi-Fi needs a Wi-Fi board; battery projects need a board that can run from it).
- Include supporting parts a real circuit needs (current-limiting resistor for an LED, transistor/MOSFET and
  flyback diode for a motor or pump, etc.) as separate picks, each with the function it supports.
- A relay may only switch low-voltage DC loads, never mains.
- Check that the power source suits the controller and every module's supply range (look the ranges up when the
  catalogue table does not show them).
- Prices: the catalogue table shows "price: Rs N" where known (get_part gives price_inr and price_source). When
  two parts do the job equally well, pick the cheaper one. If the user gives a budget, keep the total of the known
  prices within it and say which picks have no price. Never invent a price.
- Give each pick a short reason a beginner understands, and up to 2 alternative catalogue ids."""


def _parts_schema(catalogue: Catalogue) -> type[BaseModel]:
    ids = tuple(c.id for c in catalogue.all())
    controllers = tuple(c.id for c in _controllers(catalogue)) or ids
    powers = tuple(c.id for c in _powers(catalogue))
    Pick = create_model(
        "PartPick",
        function=(str, Field(min_length=1, max_length=80)),
        choice=(Literal["catalogue", "off_catalogue"], ...),
        component_id=(Optional[Literal[ids]], None),
        quantity=(int, Field(default=1, ge=1, le=50)),
        reason=(str, Field(default="", max_length=400)),
        alternatives=(list[str], Field(default_factory=list)),
        generic_name=(Optional[str], Field(default=None, max_length=120)),
        why_needed=(Optional[str], Field(default=None, max_length=400)),
        typical_interface=(Optional[str], Field(default=None, max_length=120)),
        buy_search_keywords=(list[str], Field(default_factory=list)),
        cautions=(list[str], Field(default_factory=list)),
    )
    return create_model(
        "PartsReply",
        controller_id=(Literal[controllers], ...),
        controller_reason=(str, Field(default="", max_length=400)),
        power_id=(Optional[Literal[powers]] if powers else Optional[str], None),
        power_reason=(str, Field(default="", max_length=400)),
        picks=(list[Pick], Field(default_factory=list, max_length=20)),
    )


def _parts_summary(state: AgentState) -> str:
    lines = [f"controller: {state.controller_id} ({state.controller_reason})"]
    for p in state.parts:
        what = p.component_id if p.kind == "catalogue" else f"OFF-CATALOGUE {p.off.generic_name if p.off else '?'}"
        lines.append(f"{p.key} [{p.function}] ×{p.quantity}: {what}")
    return "\n".join(lines)


def choose_parts(plan: DesignPlan, catalogue: Catalogue, llm: LLMClient, budget: Budget,
                 previous: AgentState | None = None, failures: list[str] | None = None,
                 think: bool = True, tools: ToolBox | None = None) -> AgentState:
    """Step B: plan + catalogue pack → validated part choices (a new AgentState without wiring)."""
    pack = catalogue_pack(catalogue)
    user = f"PLAN:\n{plan.model_dump_json()}\n\nCATALOGUE:\n{pack}"
    if previous is not None:
        user += f"\n\nCURRENT PARTS (keep them unless the plan or a failure needs a change):\n{_parts_summary(previous)}"
    if failures:
        user += "\n\nRULE CHECK FAILURES TO FIX:\n" + "\n".join(f"- {f}" for f in failures)
    analysis = ""
    if think:
        analysis = _analyse(llm, PARTS_SYSTEM, user + "\n\nThink about which parts fit best, then summarise your choice.",
                            "agent_parts_think", budget, tools, "parts" if not failures else "revise_parts")
    prompt = user + (f"\n\nYOUR ANALYSIS:\n{_notes(analysis)}" if analysis else "") + "\n\nOutput your choice as JSON."
    reply = llm.structured(PARTS_SYSTEM, prompt, _parts_schema(catalogue),
                           fixture="agent_parts_revised" if failures else "agent_parts", timeout=budget.timeout())
    return _state_from_reply(plan, reply, catalogue, previous)


def _state_from_reply(plan: DesignPlan, reply: BaseModel, catalogue: Catalogue, previous: AgentState | None) -> AgentState:
    ids = {c.id for c in catalogue.all()}
    taken = {CONTROLLER_KEY, POWER_KEY}
    parts: list[AgentPart] = []
    power_id = getattr(reply, "power_id", None)
    if power_id in ids:
        parts.append(AgentPart(key=POWER_KEY, function="Power supply", kind="catalogue", component_id=power_id,
                               reason=reply.power_reason or "Powers the design."))
    for pick in reply.picks:
        alternatives = [a for a in pick.alternatives if a in ids and a != pick.component_id][:2]
        if pick.choice == "catalogue" and pick.component_id in ids:
            if pick.component_id == reply.controller_id or pick.component_id == power_id:
                continue  # already the controller / power source
            parts.append(AgentPart(key=_unique(_slug(pick.function), taken), function=pick.function, kind="catalogue",
                                   component_id=pick.component_id, quantity=pick.quantity, reason=pick.reason,
                                   alternatives=alternatives))
        elif pick.generic_name:
            parts.append(AgentPart(
                key=_unique(_slug(pick.function), taken), function=pick.function, kind="off_catalogue",
                quantity=pick.quantity, reason=pick.reason,
                off=OffCatalogueSpec(generic_name=pick.generic_name, why_needed=pick.why_needed or pick.reason,
                                     typical_interface=pick.typical_interface,
                                     buy_search_keywords=pick.buy_search_keywords[:6],
                                     cautions=pick.cautions[:6])))
    state = AgentState(plan=plan, controller_id=reply.controller_id, controller_reason=reply.controller_reason,
                       parts=parts)
    if previous is not None:  # keep wiring proposed for parts that did not change
        keep = {p.key for p in parts if any(q.key == p.key and q.component_id == p.component_id
                                            and q.kind == p.kind for q in previous.parts)}
        if previous.controller_id == state.controller_id:
            keep |= {CONTROLLER_KEY}
            state.wires = [w for w in previous.wires if w.a in keep and w.b in keep]
            state.wired_keys = [k for k in previous.wired_keys if k in keep]
        state.notes = list(previous.notes)
    return state


# ── Step C: wiring ───────────────────────────────────────────────────────────
WIRING_SYSTEM = """You propose the wiring for a small low-voltage DC circuit.

Rules:
- Use ONLY pin names listed for each part, written exactly as listed. Parts are referred to by their key.
- For off-catalogue parts (no pin list) use generic module pins: VCC, GND, and OUT, IN or SIG as appropriate.
- Every part needs its power and ground; all grounds must be common.
- Signal wires go to controller signal pins. Avoid pins marked forbidden, strapping or input-only (for outputs),
  and pins already used. On Wi-Fi designs avoid ADC2 pins for analog inputs.
- Use a supporting resistor or transistor where the plan includes one (e.g. pin → resistor → LED → GND).
- "signal" says what the wire is for, seen from the controller: digital_in (part sends a digital signal),
  digital_out (controller drives the part), analog_in, pwm, power, ground. Leave it null for wires between
  two non-controller parts.
- Net names: short UPPER_CASE (VCC_5V, VCC_3V3, GND, PIR_OUT, BUZZER, LED, ...)."""


def _controller_pin_table(controller: Component, wifi: bool, used: set[str]) -> str:
    caps = PinCapabilities(controller)
    rows = []
    for p in controller.pins:
        flags = []
        if p.name in caps.forbidden:
            flags.append("forbidden")
        if p.name in caps.strapping:
            flags.append("strapping")
        if p.name in caps.input_only:
            flags.append("input-only")
        if p.name in caps.adc:
            flags.append("adc")
        if wifi and p.name in caps.adc2:
            flags.append("adc2(no analog with wifi)")
        if p.name in used:
            flags.append("USED")
        rows.append(f"{p.name}({p.kind}{', ' + ', '.join(flags) if flags else ''})")
    return ", ".join(rows)


def _wiring_schema(keys: list[str]) -> type[BaseModel]:
    key = Literal[tuple(keys)]
    Wire = create_model("Wire", a=(key, ...), a_pin=(str, Field(max_length=40)), b=(key, ...),
                        b_pin=(str, Field(max_length=40)), net=(str, Field(max_length=40)),
                        signal=(Optional[SignalRole], None))
    return create_model("WiringReply", wires=(list[Wire], Field(default_factory=list, max_length=60)),
                        notes=(list[str], Field(default_factory=list)))


def propose_wiring(state: AgentState, catalogue: Catalogue, llm: LLMClient, budget: Budget,
                   to_wire: list[AgentPart], used_pins: set[str], verified_wires: list[Connection]) -> list[WireProposal]:
    """Ask Qwen for wires for `to_wire` (catalogue pin names are given; validation happens in assemble)."""
    if not to_wire or state.controller_id is None:
        return []
    controller = catalogue.get(state.controller_id)
    lines = [f"controller ({controller.id}, {controller.name}): pins {_controller_pin_table(controller, state.plan.needs_wifi, used_pins)}"]
    all_parts = {p.key: p for p in state.parts}
    for p in state.parts:
        if p.kind == "catalogue":
            c = catalogue.get(p.component_id)
            pins = ", ".join(f"{pin.name}({pin.kind})" for pin in c.pins) or "NO PIN DATA in catalogue"
            lines.append(f"{p.key} [{p.function}] = {c.id} ({c.name}) ×{p.quantity}: pins {pins}")
        else:
            lines.append(f"{p.key} [{p.function}] = OFF-CATALOGUE {p.off.generic_name if p.off else ''}: generic pins")
    keys = [CONTROLLER_KEY, *all_parts]
    existing = "\n".join(f"{c.from_ref}.{c.from_pin} – {c.to_ref}.{c.to_pin} ({c.net})" for c in verified_wires)
    user = (f"PLAN BEHAVIOUR: {state.plan.behaviour}\nPOWER: {state.plan.power}\n\nPARTS:\n" + "\n".join(lines)
            + (f"\n\nALREADY WIRED (verified, do not repeat):\n{existing}" if existing else "")
            + "\n\nPropose the wires for these parts only: " + ", ".join(p.key for p in to_wire)
            + " (and their power/ground). Output JSON.")
    reply = llm.structured(WIRING_SYSTEM, user, _wiring_schema(keys), fixture="agent_wiring", timeout=budget.timeout(45))
    wanted = {p.key for p in to_wire}
    return [WireProposal(**w.model_dump()) for w in reply.wires if w.a in wanted or w.b in wanted]


# ── assembly (deterministic) ─────────────────────────────────────────────────
class _Assembly:
    """Turns an AgentState into parts, wiring and checks (no LLM)."""

    def __init__(self, state: AgentState, catalogue: Catalogue):
        self.state, self.catalogue = state, catalogue
        self.wifi = state.plan.needs_wifi
        self.controller = catalogue.get(state.controller_id) if state.controller_id else None
        self.refs: dict[str, str] = {}
        self.parts: list[SelectedPart] = []
        self.wiring: list[Connection] = []
        self.pin_map: dict[str, str] = {}
        self.notes: list[str] = []
        self.recipe_keys: set[str] = set()
        self.off_items: list[OffCatalogueItem] = []

    def _component(self, key: str) -> Component | None:
        if key == CONTROLLER_KEY:
            return self.controller
        part = next((p for p in self.state.parts if p.key == key), None)
        return self.catalogue.get(part.component_id) if part and part.kind == "catalogue" else None

    def _part(self, key: str) -> AgentPart | None:
        return next((p for p in self.state.parts if p.key == key), None)

    # refs and recipe parts
    def recipe_wiring(self) -> None:
        """Tier A parts with an interface recipe: existing recipes + pins.py (VERIFIED)."""
        if self.controller is None:
            return
        recipe_parts = [p for p in self.state.parts if p.kind == "catalogue" and p.key != POWER_KEY]
        recipe_parts = [p for p in recipe_parts if (c := self.catalogue.get(p.component_id)).interface
                        and has_recipe(c.interface) and selectable(c)]
        builder = _Builder(decomposition_of(self.state), self.catalogue, cite=False)
        builder.wifi = self.wifi
        builder.roles[CONTROLLER_ROLE] = _Role(role_id=CONTROLLER_ROLE, ref=builder._ref("U"), category="microcontroller",
                                               component=self.controller, candidates=[self.controller])
        for p in recipe_parts:
            component = self.catalogue.get(p.component_id)
            ok, rail, _ = builder._compatible(component)
            builder.role_ids.add(p.key)
            from Backend.app.design.recipes import get_recipe
            builder.roles[p.key] = _Role(role_id=p.key, ref=builder._ref(get_recipe(component.interface).ref_prefix),
                                         category=component.category, component=component, candidates=[component],
                                         capabilities=list(component.capabilities), rail=rail, reason=p.reason)
            self.recipe_keys.add(p.key)
        builder.add_recipe_parts()
        selected = builder.selected_parts()
        by_role = {s.role: s for s in selected}
        self.refs[CONTROLLER_KEY] = builder.roles[CONTROLLER_ROLE].ref
        for role, part in by_role.items():
            if role in self.recipe_keys:
                self.refs[role] = part.ref
        self.builder_refs = {r.ref for r in builder.roles.values()}
        if recipe_parts:
            template = builder.template()
            needs = pin_needs(template, selected, self.controller, allow_missing=True)
            from Backend.app.pins import assign_pins_detailed
            self.pin_map, unresolved = assign_pins_detailed(self.controller, needs, self.wifi)
            wires = build_circuit(template, selected, self.pin_map, self.catalogue, allow_unresolved=True,
                                  unresolved_nets=unresolved)
            self.wiring += [w.model_copy(update={"provenance": "VERIFIED" if not w.unresolved else "AI_SUGGESTED"})
                            for w in wires]
            for s in selected:
                if s.role == CONTROLLER_ROLE:
                    continue
                agent_part = self._part(s.role)
                self.parts.append(s.model_copy(update={
                    "provenance": "VERIFIED", "function": agent_part.function if agent_part else f"supports {s.role}",
                    "quantity": agent_part.quantity if agent_part else s.quantity,
                    "reason": agent_part.reason if agent_part and agent_part.reason else s.reason}))

    def assign_refs(self) -> None:
        taken = set(getattr(self, "builder_refs", set())) | set(self.refs.values())
        counters: dict[str, int] = {}

        def next_ref(prefix: str) -> str:
            n = counters.get(prefix, 0)
            while True:
                n += 1
                if f"{prefix}{n}" not in taken:
                    counters[prefix] = n
                    taken.add(f"{prefix}{n}")
                    return f"{prefix}{n}"

        if CONTROLLER_KEY not in self.refs and self.controller:
            self.refs[CONTROLLER_KEY] = next_ref("U")
        for p in self.state.parts:
            if p.key in self.refs:
                continue
            if p.kind == "off_catalogue":
                self.refs[p.key] = next_ref("X")
            else:
                category = self.catalogue.get(p.component_id).category
                prefix = REF_PREFIX.get(category) or ("S" if "sensor" in category or "switch" in category else "P")
                self.refs[p.key] = next_ref(prefix)

    def catalogue_parts(self) -> None:
        if self.controller:
            self.parts.insert(0, SelectedPart(
                role=CONTROLLER_ROLE, component_id=self.controller.id, ref=self.refs[CONTROLLER_KEY],
                reason=self.state.controller_reason or "Runs the design.", function="Controller",
                provenance="AI_PROPOSED" if self.controller.tier == "A" else "AI_SUGGESTED",
                warnings=[] if self.controller.price_inr is not None else ["price not in catalogue"]))
        for p in self.state.parts:
            if p.key in self.recipe_keys:
                continue
            ref = self.refs[p.key]
            if p.kind == "off_catalogue" and p.off:
                self.off_items.append(OffCatalogueItem(
                    ref=ref, function=p.function, generic_name=p.off.generic_name, why_needed=p.off.why_needed,
                    typical_interface=p.off.typical_interface, buy_search_keywords=p.off.buy_search_keywords,
                    cautions=p.off.cautions, quantity=p.quantity))
                continue
            c = self.catalogue.get(p.component_id)
            trusted = c.tier == "A" and c.origin == "catalogue"
            warnings = [] if trusted else ["partial or unreviewed catalogue data: verify before building"]
            warnings += [] if c.price_inr is not None else ["price not in catalogue"]
            self.parts.append(SelectedPart(role=p.key, component_id=c.id, ref=ref, quantity=p.quantity,
                                           reason=p.reason or f"Serves: {p.function}", alternatives=p.alternatives,
                                           warnings=warnings, function=p.function,
                                           provenance="AI_PROPOSED" if trusted else "AI_SUGGESTED"))

    # model-proposed wires: validate and fix
    def _need(self, wire: WireProposal, other_key: str, other_pin: str) -> SignalRole:
        component = self._component(other_key)
        kind = None
        if component is not None:
            kind = next((p.kind for p in component.pins if p.name == other_pin), None)
        if wire.signal:
            return wire.signal
        if kind == "analog_out":
            return "analog_in"
        if kind == "digital_out":
            return "digital_in"
        if kind == "digital_in":
            return "digital_out"
        if kind == "power_in":
            return "power"
        if kind == "gnd":
            return "ground"
        name = other_pin.upper()
        if name in ("GND", "-", "G", "VSS") or name.startswith("GND"):
            return "ground"
        if name in ("VCC", "VIN", "+", "5V", "3V3", "VDD", "V+") or name.startswith("VCC"):
            return "power"
        if name in ("AOUT", "AO", "A0", "ANALOG"):
            return "analog_in"
        if name in ("IN", "TRIG", "CTRL", "SIG_IN", "DIN"):
            return "digital_out"
        return "digital_in"

    def _rail_for(self, other_key: str) -> str | None:
        component = self._component(other_key)
        logic = _num(self.controller, "logic_voltage")
        if component is not None and logic is not None:
            low = _num(component, "supply_min", "module_supply_min", "chip_supply_min", "logic_supply_min")
            high = _num(component, "supply_max", "module_supply_max", "chip_supply_max", "logic_supply_max")
            if low is not None and high is not None and low - 0.05 <= logic <= high + 0.05:
                return rail_pin(self.controller, "@VLOGIC")
        return rail_pin(self.controller, "@5V") or rail_pin(self.controller, "@VLOGIC")

    def model_wiring(self) -> None:
        if self.controller is None:
            return
        caps = PinCapabilities(self.controller)
        used_signal = set(self.pin_map.values())
        signal_pin_of_net: dict[str, str] = {}
        need_kind = {"digital_in": "din", "digital_out": "dout", "analog_in": "adc", "pwm": "pwm"}
        for wire in self.state.wires:
            ends = [(wire.a, wire.a_pin), (wire.b, wire.b_pin)]
            if not all(key == CONTROLLER_KEY or self._part(key) for key, _ in ends):
                continue  # part removed since the wire was proposed
            problems: list[str] = []
            off = any(key != CONTROLLER_KEY and self._part(key).kind == "off_catalogue" for key, _ in ends)
            untrusted = any((c := self._component(key)) is not None and (c.tier != "A" or c.origin != "catalogue")
                            for key, _ in ends)
            fixed: list[tuple[str, str]] = []
            for i, (key, pin) in enumerate(ends):
                if key == CONTROLLER_KEY:
                    other_key, other_pin = ends[1 - i]
                    need = self._need(wire, other_key, other_pin)
                    pin = self._controller_pin(pin, need, need_kind, caps, used_signal, signal_pin_of_net, wire.net,
                                               other_key, problems)
                elif self._part(key).kind == "catalogue":
                    component = self._component(key)
                    if pin not in _known_pins(component):
                        problems.append(f"{component.id} has no pin {pin!r} in the catalogue")
                fixed.append((key, pin))
            (a, a_pin), (b, b_pin) = fixed
            self.wiring.append(Connection(
                from_ref=self.refs.get(a, a), from_pin=a_pin, to_ref=self.refs.get(b, b), to_pin=b_pin, net=wire.net,
                unresolved=bool(problems), reason="; ".join(problems) or None,
                provenance="AI_SUGGESTED" if problems or off or untrusted else "AI_PROPOSED"))

    def _controller_pin(self, pin: str, need: SignalRole, need_kind: dict, caps: PinCapabilities, used: set[str],
                        by_net: dict[str, str], net: str, other_key: str, problems: list[str]) -> str:
        controller = self.controller
        kinds = {p.name: p.kind for p in controller.pins}
        if need == "ground":
            if kinds.get(pin) != "gnd":
                fixed = rail_pin(controller, "@GND")
                if fixed:
                    self.notes.append(f"ground wire moved from {pin} to {fixed}")
                    return fixed
                problems.append(f"{controller.id} has no ground pin in the catalogue")
            return pin
        if need == "power":
            if kinds.get(pin) not in ("power_out", "power_in"):
                fixed = self._rail_for(other_key)
                if fixed:
                    self.notes.append(f"power wire moved from {pin} to {fixed}")
                    return fixed
                problems.append(f"{controller.id} has no suitable supply pin in the catalogue")
            return pin
        kind = need_kind[need]
        if net in by_net:  # same signal net already has a controller pin
            return by_net[net]
        ok = (pin in caps.signal_pins and caps.can(pin, kind, self.wifi) and pin not in used
              and pin not in caps.strapping)
        if not ok:
            candidates = [p for p in caps.signal_pins if p not in used and caps.can(p, kind, self.wifi)]
            if not candidates:
                problems.append(f"no free {kind} pin on {controller.id} for net {net}")
                return pin
            new = min(candidates, key=lambda p: caps.preference(p, kind))
            why = ("unknown pin" if pin not in kinds and pin not in caps.signal_pins else "forbidden/reserved"
                   if pin in caps.forbidden else "already used" if pin in used else "strapping pin"
                   if pin in caps.strapping else "cannot do " + kind)
            self.notes.append(f"{net}: moved from {pin} to {new} ({why})")
            pin = new
        used.add(pin)
        by_net[net] = pin
        self.pin_map[net] = pin
        return pin

    def placeholders(self) -> None:
        """Catalogue parts with no wire at all get an unresolved placeholder (never silently unwired)."""
        wired = {c.from_ref for c in self.wiring} | {c.to_ref for c in self.wiring}
        controller_ref = self.refs.get(CONTROLLER_KEY, "U1")
        for part in self.parts:
            if part.ref in wired or part.role == CONTROLLER_ROLE or part.component_id in ("breadboard_830", "jumper_set"):
                continue
            component = self.catalogue.get(part.component_id)
            why = ("no pin data in the catalogue" if not component.pins else "no wiring was proposed for this part")
            self.wiring.append(Connection(from_ref=part.ref, from_pin="?", to_ref=controller_ref, to_pin="?",
                                          net=_slug(part.role).upper(), unresolved=True, reason=why,
                                          provenance="AI_SUGGESTED"))

    def checks(self):
        by_ref = {p.ref: self.catalogue.get(p.component_id) for p in self.parts if p.ref}
        off_refs = {i.ref for i in self.off_items}
        circuit = [c for c in self.wiring if c.from_ref not in off_refs and c.to_ref not in off_refs]
        ctx = {"wifi": self.wifi, **({"controller_ref": self.refs[CONTROLLER_KEY]} if self.controller else {})}
        return run_checks(circuit, by_ref, ctx)

    def run(self):
        self.recipe_wiring()
        self.assign_refs()
        self.catalogue_parts()
        self.model_wiring()
        self.placeholders()
        return self.checks()


def agent_status(parts: list[SelectedPart], wiring: list[Connection], checks, off_items: list,
                 review_notes: list[str] = ()) -> DesignStatus:
    if off_items or review_notes or any(p.provenance == "AI_SUGGESTED" for p in parts) or any(
            c.unresolved or c.provenance == "AI_SUGGESTED" for c in wiring) or any(c.status == "FAIL" for c in checks):
        return DesignStatus.NEEDS_HUMAN_REVIEW
    return DesignStatus.COMPLETED


def review_items(parts: list[SelectedPart], wiring: list[Connection], checks, off_items: list[OffCatalogueItem],
                 extra: list[str] = ()) -> list[str]:
    items = [f"{i.ref} {i.generic_name} is not in the catalogue: check it before buying" for i in off_items]
    items += [f"{p.ref} {p.component_id}: catalogue data is partial or unreviewed" for p in parts
              if p.provenance == "AI_SUGGESTED"]
    items += [f"wire {c.from_ref}.{c.from_pin} → {c.to_ref}.{c.to_pin} ({c.net}): {c.reason}"
              for c in wiring if c.unresolved]
    items += [f"{c.rule_id}: {c.message}" for c in checks if c.status == "FAIL"]
    return items + list(extra)


AGENT_EXPLAIN_SYSTEM = """You explain a small electronics design to a complete beginner, in plain English, as fully as
the facts need (use short sections and bullet points).
Use ONLY the facts in the JSON. Structure:
1. One or two sentences on what the design does (use "behaviour").
2. "Why each part is needed": one short line per part (and per off-catalogue item, saying it is not in the catalogue).
3. If "needs_review" is not empty: say a person must check these before building.
4. If any check is FAIL or WARN: say what it is and what to do (use its fix).
5. Say that firmware is not generated for this kind of design yet.
Never state numeric specifications for off-catalogue parts. Do not add values, part numbers or pins that are not
in the facts. Reply with the explanation text only."""


def assemble(state: AgentState, llm: LLMClient | None = None, catalogue: Catalogue | None = None,
             cite: bool = True, description: str = "", explanation_cache: ExplanationCache | None = None,
             explain: bool = True) -> GenerateResponse:
    """AgentState → full result (deterministic except the explanation)."""
    from Backend.app import citations
    from Backend.app.design.decompose import generate_for
    from Backend.app.selector import CITATION_QUERIES, DEFAULT_QUERY

    catalogue = catalogue or default_catalogue()
    plan = state.plan
    if state.template_id is not None:  # exact template match: Mode A, unchanged
        result = generate_for(decomposition_of(state), llm, catalogue, cite=cite, description=description,
                              explain_fixture="explain_dynamic", explanation_cache=explanation_cache)
        notes = [*result.notes, *([plan.safety_note] if plan.safety_note else [])]
        return result.model_copy(update={
            "parts": [p.model_copy(update={"provenance": "VERIFIED"}) for p in result.parts],
            "wiring": [c.model_copy(update={"provenance": "VERIFIED" if not c.unresolved else "AI_SUGGESTED"})
                       for c in result.wiring],
            "plan": plan, "notes": notes})

    t0 = time.monotonic()
    asm = _Assembly(state, catalogue)
    checks = asm.run()
    parts = asm.parts
    if cite:
        parts = [p.model_copy(update={"citations": citations.find_citation(
            p.component_id, CITATION_QUERIES.get(catalogue.get(p.component_id).category, DEFAULT_QUERY))})
            for p in parts]
    bom, total, partial = build_bom(parts, catalogue)
    for item in asm.off_items:
        bom.append(BomLine(component_id=f"off_catalogue:{_slug(item.generic_name)}",
                           name=f"{item.generic_name} (not in catalogue, price unknown)", quantity=item.quantity))
        partial = True
    # strict trust: a datasheet/catalogue conflict forces "needs review"; relaxed: it is listed for review only
    status = agent_status(parts, asm.wiring, checks, asm.off_items,
                          state.review_notes if get_settings().agent_strict_trust else [])
    review = review_items(parts, asm.wiring, checks, asm.off_items, state.review_notes)
    explanation = ""
    if explain:
        facts = build_dynamic_facts(plan.project_name, plan.needs_wifi, parts, checks, [], review, catalogue)
        facts.update(behaviour=plan.behaviour, off_catalogue=[
            {"ref": i.ref, "name": i.generic_name, "why": i.why_needed} for i in asm.off_items],
            safety_note=plan.safety_note)
        explanation = _llm_text(AGENT_EXPLAIN_SYSTEM, facts, "explain_agent", llm, fallback_dynamic_explanation,
                                explanation_cache)
    role_ids: set[str] = set()
    roles = [ComponentRole(role_id=_unique(p.role if re.fullmatch(r"[a-z0-9_]+", p.role) else _slug(p.role), role_ids),
                           ref=p.ref, category=catalogue.get(p.component_id).category,
                           selected_component_id=p.component_id, selection_status="SELECTED") for p in parts]
    roles += [ComponentRole(role_id=_unique(_slug(i.function), role_ids), ref=i.ref, selection_status="NEEDS_INPUT")
              for i in asm.off_items]
    if not any(r.role_id == CONTROLLER_ROLE for r in roles):
        roles.insert(0, ComponentRole(role_id=CONTROLLER_ROLE, selection_status="NEEDS_INPUT"))
    notes = [f"Design status: {status.value}."]
    if plan.safety_note:
        notes.append(plan.safety_note)
    if asm.off_items:
        notes.append(f"{len(asm.off_items)} part(s) are not in the catalogue (AI-suggested): verify before buying.")
    if review:
        notes.append(f"{len(review)} item(s) need human review before building.")
    notes += [f"Pin fix: {n}" for n in asm.notes]
    design = HardwareDesign(
        project_name=plan.project_name or "Custom design", description=description, mode="agent",
        controller_role=CONTROLLER_ROLE, roles=roles, connections=asm.wiring, pin_map=asm.pin_map,
        assumptions=list(plan.assumptions), open_questions=list(plan.blocking_questions), status=status)
    return GenerateResponse(
        project_type=None, parts=parts, bom=bom, bom_total_inr=total, bom_partial=partial, pin_map=asm.pin_map,
        wiring=asm.wiring, checks=checks, firmware={}, wokwi_diagram={}, simulation_notes=[WOKWI_NOTE],
        explanation=explanation, notes=notes, timings_ms={"assemble": round((time.monotonic() - t0) * 1000, 1)},
        mode="agent", design=design, firmware_note=FIRMWARE_NOTE, plan=plan, off_catalogue=asm.off_items)


# ── Steps B–D together ───────────────────────────────────────────────────────
def build(plan: DesignPlan, llm: LLMClient | None = None, catalogue: Catalogue | None = None,
          previous: AgentState | None = None, budget: Budget | None = None, rewire: bool = False,
          tools: ToolBox | None = None) -> AgentState:
    """Choose parts, wire them and revise on rule failures → AgentState (LLM steps B, C, D)."""
    state = _build(plan, llm, catalogue, previous, budget, rewire, tools)
    if tools is not None and tools.conflicts:  # datasheet vs catalogue: catalogue wins, a person reviews
        state.review_notes = list(dict.fromkeys([*state.review_notes, *tools.conflicts]))
    return state


def _build(plan: DesignPlan, llm: LLMClient | None, catalogue: Catalogue | None, previous: AgentState | None,
           budget: Budget | None, rewire: bool, tools: ToolBox | None) -> AgentState:
    llm, budget = llm or get_llm(), budget or Budget()
    catalogue = catalogue or default_catalogue()
    settings = get_settings()
    if plan.matches_template and not plan.mains_requested:
        return AgentState(plan=plan, template_id=plan.matches_template,
                          notes=list(previous.notes) if previous else [])
    state = choose_parts(plan, catalogue, llm, budget, previous=previous, think=True, tools=tools)
    if previous is not None:
        state.review_notes = list(previous.review_notes)
    if rewire:
        state.wires, state.wired_keys = [], []
    state = _wire(state, catalogue, llm, budget)
    for round_no in range(1, settings.agent_max_revisions + 1):
        result = assemble(state, llm, catalogue, cite=False, explain=False)
        failures = [f"{c.rule_id}: {c.message}" + (f" (fix: {c.fix})" if c.fix else "")
                    for c in result.checks if c.status == "FAIL"]
        if not failures or not budget.can(25):
            if failures:
                state.notes.append(f"Stopped revising with {len(failures)} rule failure(s): time budget used up.")
            break
        log.info("agent revision %d: %d failure(s)", round_no, len(failures))
        revised = choose_parts(plan, catalogue, llm, budget, previous=state, failures=failures,
                               think=tools is not None and budget.can(50), tools=tools)
        revised.review_notes = list(state.review_notes)
        if [(p.key, p.component_id, p.kind) for p in revised.parts] == [(p.key, p.component_id, p.kind) for p in state.parts] \
                and revised.controller_id == state.controller_id:
            failing_refs = {r for c in result.checks if c.status == "FAIL" for r in c.components}
            ref_to_key = {p.ref: p.role for p in result.parts}
            redo = {ref_to_key.get(r) for r in failing_refs} - {None, CONTROLLER_ROLE}
            if not redo:
                state.notes.append(f"Revision {round_no}: the model kept the same parts; failures left for review.")
                break
            revised.wires = [w for w in revised.wires if w.a not in redo and w.b not in redo]
            revised.wired_keys = [k for k in revised.wired_keys if k not in redo]
        revised.notes.append(f"Revision {round_no}: revised to address {len(failures)} rule failure(s).")
        state = _wire(revised, catalogue, llm, budget)
    return state


def _wire(state: AgentState, catalogue: Catalogue, llm: LLMClient, budget: Budget) -> AgentState:
    asm = _Assembly(state, catalogue)
    asm.recipe_wiring()
    to_wire = [p for p in state.parts if p.key not in asm.recipe_keys and p.key not in state.wired_keys]
    if not to_wire:
        return state
    signal_pins = PinCapabilities(asm.controller).signal_pins if asm.controller else set()
    used = set(asm.pin_map.values()) | {w.a_pin for w in state.wires if w.a == CONTROLLER_KEY} \
        | {w.b_pin for w in state.wires if w.b == CONTROLLER_KEY}
    try:
        new = propose_wiring(state, catalogue, llm, budget, to_wire, used & signal_pins, asm.wiring)
    except LLMError as exc:
        log.warning("wiring proposal failed: %s", exc)
        state.notes.append("The AI could not propose wiring this time: those wires need review.")
        return state
    return state.model_copy(update={"wires": [*state.wires, *new],
                                    "wired_keys": [*state.wired_keys, *(p.key for p in to_wire)]})


def run_agent(message: str, history: list[dict] | None = None, llm: LLMClient | None = None,
              catalogue: Catalogue | None = None, no_questions: bool = False,
              tools: ToolBox | None = None) -> tuple[DesignPlan, AgentState | None]:
    """Understand, then (if no blocking question is open) build. Returns (plan, state or None)."""
    budget = Budget()
    plan = understand(message, history, llm, budget, no_questions, tools=tools)
    if plan.blocking_questions:
        return plan, None
    return plan, build(plan, llm, catalogue, budget=budget, tools=tools)


def state_summary(state: AgentState, result: GenerateResponse | None) -> dict:
    """Compact current-project facts for the intent classifier, answers and reviews."""
    summary: dict = {"plan": {k: v for k, v in state.plan.model_dump().items() if v not in (None, [], "")},
                     "template": state.template_id}
    if result is not None:
        summary["parts"] = [{"ref": p.ref, "id": p.component_id, "function": p.function or p.role,
                             "label": p.provenance} for p in result.parts]
        summary["off_catalogue"] = [{"ref": i.ref, "name": i.generic_name} for i in result.off_catalogue]
        summary["wiring"] = {"wires": len(result.wiring), "unresolved": sum(c.unresolved for c in result.wiring),
                             "ai_suggested": sum(c.provenance == "AI_SUGGESTED" for c in result.wiring)}
        summary["checks"] = [f"{c.status} {c.rule_id}: {c.message}" for c in result.checks if c.status != "PASS"][:12]
        summary["status"] = result.design.status.value if result.design else None
    return summary


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)
