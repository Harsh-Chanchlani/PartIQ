"""
Mode B: dynamic generation for requests no verified template covers.

decomposition → blocks → roles (catalogue.by_capability, Tier A only) → recipe
parts → one CircuitTemplate → pins.assign_pins_detailed (all roles together) →
circuit.build_circuit(allow_unresolved) → rules R01–R13 → BOM → explanation.

Deterministic except the explanation. Ranking per role:
  1. parts that are compatible first: they have a wiring recipe, a recipe rail is inside
     their known supply range, and their known signal level suits the controller
     (or the recipe shifts it);
  2. then the parts that cover the most still-requested capabilities (one combined
     temperature/humidity sensor instead of two parts);
  3. then the selector's Mode B key: cheapest known price, most verified specs, catalogue order.

Nothing is guessed: a role with no Tier A part is NO_TIER_A_MATCH (Tier B parts
are listed as suggestions), a wire catalogue data cannot build is UNRESOLVED,
and the design is then NEEDS_HUMAN_REVIEW. Firmware and Wokwi are not generated.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

from Backend.app import citations
from Backend.app.bom import build_bom
from Backend.app.capabilities import capability_ids, is_controller_feature, load_capabilities
from Backend.app.catalogue import Catalogue, default_catalogue, selectable
from Backend.app.circuit import build_circuit, pin_needs
from Backend.app.design.models import (
    ComponentRole,
    Decomposition,
    FunctionalBlock,
    HardwareDesign,
    compute_status,
)
from Backend.app.design.recipes import (
    SELF,
    SUPPLY_TOKEN,
    Recipe,
    expand,
    get_recipe,
    has_recipe,
    part_role_name,
    role_spec,
)
from Backend.app.explain import ExplanationCache, build_dynamic_facts, explain_dynamic
from Backend.app.llm import LLMClient
from Backend.app.pins import assign_pins_detailed, logic_condition
from Backend.app.projects import CONTROLLER_ROLE, CircuitTemplate, ConnectionSpec, parse_optional_if
from Backend.app.rules import run_checks
from Backend.app.schemas import Component, Connection, GenerateResponse, SelectedPart
from Backend.app.selector import (CITATION_QUERIES, DEFAULT_QUERY, buildable_first, controller_ok, evidence_key,
                                  supply_check)

FIRMWARE_NOTE = "Firmware is only generated for verified template projects in this version."
WOKWI_NOTE = "Wokwi diagrams are only generated for verified template projects in this version."
DEFAULT_NAME = "Custom design"
TOLERANCE_V = 0.05


@dataclass
class _Role:
    role_id: str
    ref: str
    category: str | None
    component: Component | None
    candidates: list[Component] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)  # requested capabilities this role covers
    reason: str = ""
    warnings: list[str] = field(default_factory=list)
    rail: str = "vlogic"
    parent: str | None = None  # main role that needed this recipe part
    drives: str | None = None
    unmatched_reason: str | None = None

    @property
    def selected(self) -> bool:
        return self.component is not None


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "block"


def _unique(base: str, taken: set[str]) -> str:
    name, n = base, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    taken.add(name)
    return name


def _num(component: Component, name: str) -> float | None:
    spec = component.specs.get(name)
    value = spec.value if spec else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _uses_supply(recipe: Recipe) -> bool:
    return any(SUPPLY_TOKEN in str(item) for line in recipe.connections for item in line[:2])


def _wireable(component: Component) -> bool:
    """Has a wiring recipe and every pin the recipe connects on the part itself (self.<PIN>) exists in the
    catalogue. A part that fails this can still be chosen, but its wires would be UNRESOLVED."""
    if not has_recipe(component.interface):
        return False
    recipe = get_recipe(component.interface)
    names = {p.name for p in component.pins}
    needed = [str(item).split(".", 1)[1] for line in recipe.connections for item in line[:2]
              if str(item).startswith("self.")]
    # `A|B`: any one of the names will do; `X?`: optional (some parts of the interface lack it)
    return all(pin.endswith("?") or any(c in names for c in pin.split("|")) for pin in needed)


def _inductive(component: Component) -> bool:
    """Inductive load? The catalogue `inductive` spec decides; without it, an inductive category or
    unknown counts as inductive, so the flyback diode is kept (harmless across a resistive load)."""
    spec = component.specs.get("inductive")
    if spec is not None and isinstance(spec.value, bool):
        return spec.value
    return True  # INDUCTIVE categories and unknown loads both keep the diode


class _Builder:
    """Collects roles, recipe connections and selected parts for one design."""

    def __init__(self, dec: Decomposition, catalogue: Catalogue, cite: bool):
        self.dec, self.catalogue, self.cite = dec, catalogue, cite
        self.order = {c.id: i for i, c in enumerate(catalogue.all())}
        self.labels = {c.id: c.label for c in load_capabilities()}
        self.refs: Counter = Counter()
        self.role_ids: set[str] = {CONTROLLER_ROLE}
        self.roles: dict[str, _Role] = {}
        self.connections: list[ConnectionSpec] = []
        self.placeholders: list[Connection] = []  # roles that cannot be wired at all
        self.blocks: list[FunctionalBlock] = []
        self.wifi = dec.wifi

    # ── helpers ──────────────────────────────────────────────────────────────
    def _ref(self, prefix: str) -> str:
        self.refs[prefix] += 1
        return f"{prefix}{self.refs[prefix]}"

    def _rank(self, components: list[Component], key=None) -> list[Component]:
        key = key or (lambda c: ())
        return sorted(components, key=lambda c: (*key(c), *evidence_key(c, self.order[c.id])))

    def _ranking_phrase(self, ranked: list[Component]) -> str | None:
        if len(ranked) < 2:
            return None
        if ranked[0].price_inr is not None:
            return "is the cheapest suitable option"
        return f"is first of {len(ranked)} candidates (prices not yet in catalogue; most verified specs first)"

    @property
    def controller(self) -> Component | None:
        role = self.roles.get(CONTROLLER_ROLE)
        return role.component if role else None

    def _logic(self) -> float | None:
        return _num(self.controller, "logic_voltage") if self.controller else None

    def _rail_volts(self, rail: str) -> float | None:
        return self._logic() if rail == "vlogic" else 5.0

    # ── controller ───────────────────────────────────────────────────────────
    def select_controller(self, bluetooth: bool) -> None:
        pref = self.dec.controller_preference
        everything = self.catalogue.by_category("microcontroller")
        valid = [c for c in everything if selectable(c) and controller_ok(c, pref, self.wifi)
                 and (not bluetooth or "comm.bluetooth" in c.capabilities)]
        ranked = buildable_first(self._rank(valid))
        role = _Role(role_id=CONTROLLER_ROLE, ref=self._ref("U"), category="microcontroller",
                     component=ranked[0] if ranked else None, candidates=ranked,
                     suggestions=[c.id for c in everything if c.tier == "B"])
        if role.selected:
            facts = []
            if pref:
                facts.append("matches your controller choice")
            if self.wifi:
                facts.append("has built-in Wi-Fi")
            if bluetooth:
                facts.append("offers Bluetooth")
            logic = _num(role.component, "logic_voltage")
            if logic is not None:
                facts.append(f"uses {logic:g} V logic")
            phrase = self._ranking_phrase(ranked)
            facts += [phrase] if phrase else []
            role.reason = "Chosen because it " + ", ".join(facts) + "." if facts else "Only suitable controller."
        else:
            wanted = " ".join(filter(None, [pref, "with Wi-Fi" if self.wifi else None, "with Bluetooth" if bluetooth else None]))
            role.unmatched_reason = f"no Tier A controller{' ' + wanted if wanted else ''} in the catalogue"
        self.roles[CONTROLLER_ROLE] = role

    # ── capability roles ─────────────────────────────────────────────────────
    def _compatible(self, component: Component) -> tuple[bool, str, bool]:
        """(compatible, rail, supply_known) for a part with this controller."""
        if not has_recipe(component.interface):
            return False, "vlogic", False
        recipe = get_recipe(component.interface)
        rail, supply_known, ok = recipe.supply_rails[0], False, True
        if _uses_supply(recipe):
            low, high = _num(component, "supply_min"), _num(component, "supply_max")
            if low is not None and high is not None:
                supply_known = True
                fits = [r for r in recipe.supply_rails if (v := self._rail_volts(r)) is not None
                        and low - TOLERANCE_V <= v <= high + TOLERANCE_V]
                rail, ok = (fits[0], True) if fits else (recipe.supply_rails[0], False)
        logic = self._logic()
        condition = logic_condition(self.controller) if self.controller else None
        if component.signal_voltage is not None and logic is not None \
                and component.signal_voltage > logic + TOLERANCE_V and condition not in recipe.level_shifted:
            ok = False
        return ok, rail, supply_known

    def add_block(self, label: str, capability: str, remaining: list[str]) -> None:
        block_id = _unique(_slug(label), {b.id for b in self.blocks})
        if is_controller_feature(capability):
            self.blocks.append(FunctionalBlock(id=block_id, label=label, capability=capability, role_id=CONTROLLER_ROLE))
            return
        for role in self.roles.values():  # a part already chosen may cover it (e.g. temperature + humidity)
            if role.parent is None and role.selected and role.role_id != CONTROLLER_ROLE \
                    and capability in role.component.capabilities and capability not in role.capabilities:
                role.capabilities.append(capability)
                self.blocks.append(FunctionalBlock(id=block_id, label=label, capability=capability, role_id=role.role_id))
                return
        role_id = _unique(capability.split(".", 1)[1], self.role_ids)
        wanted = set(remaining)

        def key(c: Component) -> tuple:
            ok, _, supply_known = self._compatible(c)
            return (not ok, not _wireable(c), -len(set(c.capabilities) & wanted), not supply_known)

        ranked = self._rank([c for c in self.catalogue.by_capability(capability, tier="A") if selectable(c)], key)
        suggestions = [c.id for c in self.catalogue.by_capability(capability, tier="B")]
        if not ranked:
            role = _Role(role_id=role_id, ref=self._ref("X"), category=None, component=None,
                         suggestions=suggestions, capabilities=[capability],
                         unmatched_reason=f"no Tier A part provides {capability}")
        else:
            component = ranked[0]
            recipe = get_recipe(component.interface) if has_recipe(component.interface) else None
            ok, rail, _ = self._compatible(component)
            role = _Role(role_id=role_id, ref=self._ref(recipe.ref_prefix if recipe else "X"),
                         category=component.category, component=component, candidates=ranked,
                         suggestions=suggestions, capabilities=[capability], rail=rail)
            facts = ["provides " + ", ".join(self.labels.get(cap, cap).lower()
                                             for cap in component.capabilities if cap in wanted or cap == capability)]
            if recipe and _uses_supply(recipe):
                volts = self._rail_volts(rail)
                if volts is not None:
                    phrase, warning = supply_check(component, volts)
                    facts += [phrase] if phrase else []
                    role.warnings += [warning] if warning else []
            phrase = self._ranking_phrase(ranked)
            facts += [phrase] if phrase else []
            if not ok:
                role.warnings.append("no fully compatible Tier A part; see the rule checks")
            role.reason = "Chosen because it " + ", ".join(facts) + "."
        self.roles[role_id] = role
        self.blocks.append(FunctionalBlock(id=block_id, label=label, capability=capability, role_id=role_id))

    # ── recipes ──────────────────────────────────────────────────────────────
    def _pick_part(self, local: str, part, parent: _Role) -> _Role:
        name = part_role_name(parent.role_id, local, part)
        if part.component:
            try:
                component = self.catalogue.get(part.component)
            except KeyError:
                return _Role(role_id=name, ref=self._ref(part.ref_prefix), category=None, component=None,
                             parent=parent.role_id, unmatched_reason=f"{part.component} is not in the catalogue")
            if not selectable(component):
                return _Role(role_id=name, ref=self._ref(part.ref_prefix), category=component.category,
                             component=None, suggestions=[component.id], parent=parent.role_id,
                             unmatched_reason=f"{component.id} is Tier {component.tier} (partial data)")
            pool = [component]
        else:
            everything = self.catalogue.by_category(part.category)
            pool = [c for c in everything if selectable(c)
                    and all(c.specs.get(k) is not None and c.specs[k].value == v for k, v in part.require.items())]
            if not pool:
                need = f" with {', '.join(f'{k}={v}' for k, v in part.require.items())}" if part.require else ""
                return _Role(role_id=name, ref=self._ref(part.ref_prefix), category=part.category, component=None,
                             suggestions=[c.id for c in everything if c.tier == "B"], parent=parent.role_id,
                             unmatched_reason=f"no Tier A {part.category}{need} in the catalogue")
        ranked = self._rank(pool)
        facts = [f"is needed by the {parent.component.interface.replace('_', ' ')} wiring for {parent.role_id.replace('_', ' ')}"]
        if part.require:
            facts.append("meets " + ", ".join(f"{k} = {v}" for k, v in part.require.items()))
        if part.component:
            facts.append("is the value this circuit needs")
        phrase = self._ranking_phrase(ranked)
        facts += [phrase] if phrase else []
        return _Role(role_id=name, ref=self._ref(part.ref_prefix), category=ranked[0].category, component=ranked[0],
                     candidates=ranked, parent=parent.role_id, reason="Chosen because it " + ", ".join(facts) + ".")

    def add_recipe_parts(self) -> None:
        condition = logic_condition(self.controller) if self.controller else None
        for role in [r for r in self.roles.values() if r.parent is None and r.role_id != CONTROLLER_ROLE]:
            if not role.selected or not has_recipe(role.component.interface):
                why = role.unmatched_reason or f"no wiring recipe for interface {role.component.interface!r}"
                self.placeholders.append(Connection(from_ref=role.ref, from_pin="?", to_ref=self.roles[CONTROLLER_ROLE].ref,
                                                    to_pin="?", net=role.role_id.upper(), unresolved=True, reason=why))
                continue
            recipe = get_recipe(role.component.interface)
            names = {SELF: role.role_id}
            chosen: dict[str, Component] = {}
            for local, part in recipe.parts.items():
                if part.include_if == "inductive" and not _inductive(role.component):
                    continue
                if part.when and part.when != condition:
                    continue
                if part.optional_if:
                    other, spec = parse_optional_if(part.optional_if)
                    flag = chosen[other].specs.get(spec) if other in chosen else None
                    if flag is not None and flag.value is True:
                        continue  # e.g. the driver has built-in flyback
                name = part_role_name(role.role_id, local, part)
                if part.shared and name in self.roles:
                    names[local] = name
                    if self.roles[name].selected:
                        chosen[local] = self.roles[name].component
                    continue
                self.role_ids.add(name)
                extra = self._pick_part(local, part, role)
                if part.drives:
                    extra.drives = role.role_id if part.drives == SELF else part_role_name(role.role_id, part.drives, recipe.parts[part.drives])
                self.roles[name] = extra
                names[local] = name
                if extra.selected:
                    chosen[local] = extra.component
            for conn in expand(recipe, role.role_id, role.rail, names):
                if conn not in self.connections:  # shared parts repeat lines (e.g. supply GND)
                    self.connections.append(conn)

    # ── outputs ──────────────────────────────────────────────────────────────
    def template(self) -> CircuitTemplate:
        roles = {name: role_spec(r.category or (r.component.category if r.component else "unknown"), r.ref,
                                 component=r.component.id if r.component else None, drives=r.drives)
                 for name, r in self.roles.items()}
        return CircuitTemplate(name=self.dec.project_name or DEFAULT_NAME, roles=roles, connections=self.connections)

    def selected_parts(self) -> list[SelectedPart]:
        parts = []
        for r in self.roles.values():
            if not r.selected:
                continue
            warnings = list(r.warnings) + (["price not in catalogue"] if r.component.price_inr is None else [])
            query = CITATION_QUERIES.get(r.component.category, DEFAULT_QUERY)
            parts.append(SelectedPart(
                role=r.role_id, component_id=r.component.id, ref=r.ref, reason=r.reason,
                citations=citations.find_citation(r.component.id, query) if self.cite else [],
                alternatives=[c.id for c in r.candidates[1:3]], warnings=warnings,
            ))
        return parts

    def design_roles(self, parts: list[SelectedPart]) -> list[ComponentRole]:
        evidence = {p.role: p.citations for p in parts}
        return [ComponentRole(
            role_id=r.role_id, ref=r.ref,
            capability=r.capabilities[0] if r.capabilities and r.role_id != CONTROLLER_ROLE else None,
            interface=r.component.interface if r.component else None, category=r.category,
            selected_component_id=r.component.id if r.component else None,
            candidates=[c.id for c in r.candidates], suggestions=r.suggestions,
            selection_status="SELECTED" if r.selected else "NO_TIER_A_MATCH",
            evidence=evidence.get(r.role_id, []),
        ) for r in self.roles.values()]

    def review_items(self, wiring: list[Connection]) -> list[str]:
        items = []
        for r in self.roles.values():
            if not r.selected:
                hint = f" (partial-data options: {', '.join(r.suggestions)})" if r.suggestions else ""
                items.append(f"{r.role_id}: {r.unmatched_reason}{hint}")
        items += [f"wire {c.from_ref}.{c.from_pin} → {c.to_ref}.{c.to_pin} ({c.net}): {c.reason}"
                  for c in wiring if c.unresolved]
        return items


def _split_blocks(dec: Decomposition) -> tuple[list[tuple[str, str]], list[str]]:
    """(label, capability) pairs with known capabilities, and the rest as unsupported text."""
    known, unsupported = [], list(dec.unsupported)
    for block in dec.blocks:
        if block.capability in capability_ids():
            known.append((block.label, block.capability))
        else:
            unsupported.append(block.label)
    return known, list(dict.fromkeys(unsupported))


def generate_dynamic(dec: Decomposition, llm: LLMClient | None = None, catalogue: Catalogue | None = None,
                     cite: bool = True, description: str = "", explain_fixture: str = "explain_dynamic",
                     explanation_cache: ExplanationCache | None = None) -> GenerateResponse:
    """Run Mode B for a decomposition (no matching template) and return everything the UI shows."""
    from Backend.app.pipeline import _step  # shared step timing and error mapping

    catalogue = catalogue or default_catalogue()
    t: dict[str, float] = {}
    with _step("blocks", t):
        blocks, unsupported = _split_blocks(dec)
        builder = _Builder(dec, catalogue, cite)
        builder.wifi = dec.wifi or any(cap == "comm.wifi" for _, cap in blocks)
    with _step("select", t):
        builder.select_controller(bluetooth=any(cap == "comm.bluetooth" for _, cap in blocks))
        for i, (label, capability) in enumerate(blocks):
            remaining = [cap for _, cap in blocks[i:] if not is_controller_feature(cap)]
            builder.add_block(label, capability, remaining)
        builder.add_recipe_parts()
        template = builder.template()
        parts = builder.selected_parts()
    controller = builder.controller
    pin_map: dict[str, str] = {}
    unresolved_nets: dict[str, str] = {}
    with _step("pins", t):
        if controller:
            needs = pin_needs(template, parts, controller, allow_missing=True)
            pin_map, unresolved_nets = assign_pins_detailed(controller, needs, builder.wifi)
    with _step("circuit", t):
        wiring = build_circuit(template, parts, pin_map, catalogue, allow_unresolved=True,
                               unresolved_nets=unresolved_nets) + builder.placeholders
    with _step("checks", t):
        by_ref = {p.ref: catalogue.get(p.component_id) for p in parts}
        ctx = {"wifi": builder.wifi, **({"controller_ref": builder.roles[CONTROLLER_ROLE].ref} if controller else {})}
        checks = run_checks(wiring, by_ref, ctx)
    with _step("bom", t):
        bom, total, partial = build_bom(parts, catalogue)
    roles = builder.design_roles(parts)
    status = compute_status(roles, wiring, checks, firmware_generated=False)
    review = builder.review_items(wiring)
    name = dec.project_name or DEFAULT_NAME
    with _step("explain", t):
        facts = build_dynamic_facts(name, builder.wifi, parts, checks, unsupported, review, catalogue)
        explanation = explain_dynamic(facts, llm, fixture=explain_fixture, cached=explanation_cache)

    notes = [f"Design status: {status.value}."]
    if unsupported:
        notes.append("Not supported (no catalogue part offers this): " + "; ".join(unsupported) + ".")
    if review:
        notes.append(f"{len(review)} item(s) need human review before building.")
    if dec.budget_inr is not None and total is not None and total > dec.budget_inr:
        notes.append(f"Estimated total ₹{total:g} exceeds your budget of ₹{dec.budget_inr} (no parts were dropped).")
    design = HardwareDesign(
        project_name=name, description=description, mode="dynamic", blocks=builder.blocks, roles=roles,
        connections=wiring, pin_map=pin_map, unsupported_requirements=unsupported,
        assumptions=["Modules are powered from the first recipe rail inside their catalogue supply range "
                     "(logic rail first); with no supply range in the catalogue the logic rail is used and flagged."],
        open_questions=list(dec.questions), status=status,
    )
    t["total"] = round(sum(t.values()), 1)
    return GenerateResponse(
        project_type=None, parts=parts, bom=bom, bom_total_inr=total, bom_partial=partial, pin_map=pin_map,
        wiring=wiring, checks=checks, firmware={}, wokwi_diagram={}, simulation_notes=[WOKWI_NOTE],
        explanation=explanation, questions=list(dec.questions), notes=notes, timings_ms=t,
        mode="dynamic", design=design, firmware_note=FIRMWARE_NOTE, unsupported=unsupported,
    )
