"""
Part selection: template roles → catalogue components. Deterministic, no LLM.

For each role: candidates from the role's category (or its pinned component),
hard filters for the controller, then cheapest known price wins (unknown price
ranks last, ties keep catalogue order). Reasons are built from catalogue specs;
problems that are not hard failures (unknown supply range, unknown prices)
become warnings on the part instead of silently passing.
"""

from Backend.app import citations
from Backend.app.catalogue import Catalogue, default_catalogue, selectable
from Backend.app.firmware import BOARDS
from Backend.app.pins import logic_condition
from Backend.app.projects import CONTROLLER_ROLE, ProjectTemplate, RoleSpec, parse_optional_if
from Backend.app.schemas import Component, Requirements, SelectedPart

CITATION_QUERIES = {
    "microcontroller": "supply voltage GPIO current",
    "soil_sensor": "operating voltage output",
    "pump": "rated voltage current",
    "mosfet": "gate threshold voltage drain current",
    "diode": "reverse voltage forward current",
    "distance_sensor": "operating voltage trigger echo",
    "motion_sensor": "supply voltage output level",
    "relay_module": "coil voltage current",
}
DEFAULT_QUERY = "electrical characteristics supply voltage"
RAIL_VOLTS = {"@5V": 5.0}  # @VLOGIC uses the controller's logic_voltage


class SelectionError(ValueError):
    """No catalogue component can fill a required role."""


def _num(component: Component, field: str) -> float | None:
    spec = component.specs.get(field)
    value = spec.value if spec else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _flag(component: Component, field: str) -> bool | None:
    spec = component.specs.get(field)
    return spec.value if spec and isinstance(spec.value, bool) else None


def _score(item: tuple[int, Component]) -> tuple:
    index, component = item
    return (component.price_inr is None, component.price_inr or 0.0, index)


def role_candidates(role: RoleSpec, catalogue: Catalogue) -> list[Component]:
    """Parts that may fill `role`: only Tier A (complete data) is ever auto-selected."""
    if role.component:
        component = catalogue.get(role.component)
        if component.category != role.category:
            raise SelectionError(f"{role.component} is {component.category}, not {role.category}")
        if not selectable(component):
            raise SelectionError(f"{role.component} is Tier {component.tier} ({component.origin}) and cannot be auto-selected")
        return [component]
    return [c for c in catalogue.by_category(role.category) if selectable(c)]


def buildable_controller(component: Component) -> bool:
    """A board the pipeline can generate firmware, pin maps and Wokwi diagrams for (firmware.BOARDS)."""
    return any(component.id == key or component.id.startswith(key) for key in BOARDS)


def buildable_first(controllers: list[Component]) -> list[Component]:
    """Ranked controllers with the buildable boards first (stable: price order is kept within each group), so a
    cheaper board without firmware support (NodeMCU, Nano) is never auto-picked over the ESP32 or Uno."""
    return sorted(controllers, key=lambda c: not buildable_controller(c))


def controller_ok(component: Component, controller: str | None, wifi: bool) -> bool:
    """Matches the requested controller family (id prefix, e.g. "esp32") and has Wi-Fi if needed."""
    if controller and not component.id.startswith(controller):
        return False
    return not wifi or _flag(component, "wifi") is True


def _controller_ok(component: Component, req: Requirements) -> bool:
    return controller_ok(component, req.controller, req.wifi)


def verified_spec_count(component: Component) -> int:
    """How many of the part's specs are datasheet-verified (Mode B tie-break)."""
    return sum(spec.verified for spec in component.specs.values())


def evidence_key(component: Component, index: int) -> tuple:
    """Mode B ranking: cheapest known price, then most verified specs, then catalogue order."""
    return (component.price_inr is None, component.price_inr or 0.0, -verified_spec_count(component), index)


def _rank(components: list[Component], all_in_category: list[Component]) -> list[Component]:
    order = {c.id: i for i, c in enumerate(all_in_category)}
    return [c for _, c in sorted(((order[c.id], c) for c in components), key=_score)]


def _supply_rail(template: ProjectTemplate, role_name: str, controller: Component) -> float | None:
    """Voltage the template feeds this role from the controller (@VLOGIC / @5V), if any."""
    for conn in template.connections:
        for this, other in ((conn.a, conn.b), (conn.b, conn.a)):
            if this.role == role_name and other.role == CONTROLLER_ROLE and other.pin in ("@VLOGIC", "@5V"):
                return RAIL_VOLTS.get(other.pin) or _num(controller, "logic_voltage")
    return None


def supply_check(component: Component, volts: float) -> tuple[str | None, str | None]:
    """(reason phrase, warning) for powering `component` at `volts`."""
    low, high = _num(component, "supply_min"), _num(component, "supply_max")
    if low is None or high is None:
        return None, f"supply range not in catalogue: cannot confirm {component.name} works at {volts:g} V"
    if low <= volts <= high:
        return f"works at {volts:g} V (supply {low:g}–{high:g} V)", None
    return None, f"{component.name} needs {low:g}–{high:g} V but is fed {volts:g} V"


def _reason(role_name: str, role: RoleSpec, component: Component, req: Requirements,
            n_candidates: int, supply_phrase: str | None) -> str:
    facts: list[str] = []
    if role_name == CONTROLLER_ROLE:
        if req.controller:
            facts.append("matches your controller choice")
        if req.wifi and _flag(component, "wifi"):
            facts.append("has built-in Wi-Fi")
        logic = _num(component, "logic_voltage")
        if logic is not None:
            facts.append(f"uses {logic:g} V logic")
    if supply_phrase:
        facts.append(supply_phrase)
    if role.signal:
        facts.append(f"provides the {role.signal} signal this project reads")
    if role.drives:
        if _flag(component, "logic_level"):
            vth = _num(component, "vgs_th_max")
            facts.append("is a logic-level MOSFET" + (f" (V_GS(th) ≤ {vth:g} V)" if vth is not None else ""))
        facts.append(f"switches the {role.drives}")
    if role.component:
        facts.append("is the value this circuit needs")
    if n_candidates > 1:
        facts.append("is the cheapest suitable option" if component.price_inr is not None
                     else f"is first of {n_candidates} candidates (prices not yet in catalogue)")
    return "Chosen because it " + ", ".join(facts) + "." if facts else "Only catalogue part in this category."


def skip_optional(role: RoleSpec, chosen: dict[str, Component]) -> bool:
    """True when `optional_if` says the role is not needed (e.g. the driver has built-in flyback)."""
    if not role.optional_if:
        return False
    other, spec = parse_optional_if(role.optional_if)
    return other in chosen and _flag(chosen[other], spec) is True  # unknown → keep the part


def select_parts(req: Requirements, template: ProjectTemplate, catalogue: Catalogue | None = None,
                 cite: bool = True) -> list[SelectedPart]:
    """Pick one component per active role, controller first."""
    catalogue = catalogue or default_catalogue()
    names = [CONTROLLER_ROLE] + [n for n in template.roles if n != CONTROLLER_ROLE]
    chosen: dict[str, Component] = {}
    parts: list[SelectedPart] = []

    for name in names:
        role = template.roles[name]
        if name != CONTROLLER_ROLE:
            if role.when and role.when != logic_condition(chosen[CONTROLLER_ROLE]):
                continue
            if skip_optional(role, chosen):
                continue

        pool = role_candidates(role, catalogue)
        valid = [c for c in pool if _controller_ok(c, req)] if name == CONTROLLER_ROLE else pool
        if not valid:
            wanted = f"controller {req.controller!r}" if req.controller else "a controller"
            raise SelectionError(
                f"No {role.category} for role {name}"
                + (f": no {wanted}{' with Wi-Fi' if req.wifi else ''} in the catalogue" if name == CONTROLLER_ROLE else "")
            )
        ranked = _rank(valid, pool)
        if name == CONTROLLER_ROLE:
            ranked = buildable_first(ranked)
        component = ranked[0]
        chosen[name] = component

        warnings: list[str] = []
        supply_phrase = None
        if name != CONTROLLER_ROLE:
            volts = _supply_rail(template, name, chosen[CONTROLLER_ROLE])
            if volts is not None:
                supply_phrase, warning = supply_check(component, volts)
                if warning:
                    warnings.append(warning)
        if component.price_inr is None:
            warnings.append("price not in catalogue")

        query = CITATION_QUERIES.get(role.category, DEFAULT_QUERY)
        parts.append(SelectedPart(
            role=name,
            component_id=component.id,
            ref=role.ref,
            reason=_reason(name, role, component, req, len(ranked), supply_phrase),
            citations=citations.find_citation(component.id, query) if cite else [],
            alternatives=[c.id for c in ranked[1:3]],
            warnings=warnings,
        ))
    return parts


def budget_note(req: Requirements, parts: list[SelectedPart], catalogue: Catalogue | None = None) -> str | None:
    """A note if the known total exceeds the budget or the total cannot be known; parts are never dropped."""
    if req.budget_inr is None:
        return None
    catalogue = catalogue or default_catalogue()
    prices = [catalogue.get(p.component_id).price_inr for p in parts for _ in range(p.quantity)]
    known = sum(price for price in prices if price is not None)
    missing = sum(price is None for price in prices)
    if known > req.budget_inr:
        return f"Estimated total ₹{known:g} exceeds your budget of ₹{req.budget_inr} (no parts were dropped)."
    if missing:
        return (f"Cannot confirm the ₹{req.budget_inr} budget: {missing} part(s) have no price yet "
                f"(known so far ₹{known:g}).")
    return None
