"""
Circuit building: template connections → concrete ref.pin `Connection`s.

`role.PIN` becomes `<ref>.PIN`; signal tokens (`@ADC/@DIN/@DOUT/@PWM/@SDA/@SCL`)
come from the pin map (keyed by net); `@VLOGIC/@5V/@GND` are looked up in the
controller's pins.

Template mode (Mode A, the default): a rail the catalogue does not define keeps
its token (e.g. "@GND") and is reported by `unknown_pins`, never guessed.

`allow_unresolved=True` (Mode B): anything catalogue data cannot resolve (a role
with no Tier A part, a pin the part does not list, a missing rail, a net without
a pin) becomes a `Connection(unresolved=True, reason=...)` instead of an error.
"""

from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.pins import SIGNAL_NEED_TOKENS, PinCapabilities, logic_condition, rail_pin
from Backend.app.projects import CONTROLLER_ROLE, CircuitTemplate, ConnectionSpec, Endpoint
from Backend.app.schemas import Component, Connection, SelectedPart


class CircuitError(ValueError):
    """The template cannot be wired with the selected parts."""


def _by_role(parts: list[SelectedPart]) -> dict[str, SelectedPart]:
    return {p.role: p for p in parts}


def _conditional(template: CircuitTemplate, role: str) -> bool:
    spec = template.roles[role]
    return bool(spec.optional_if or spec.when)


def _with_missing(template: CircuitTemplate, parts: list[SelectedPart],
                  controller: Component | None) -> list[tuple[ConnectionSpec, list[str]]]:
    """Connections whose condition holds, each with the roles it needs that were not selected."""
    selected = _by_role(parts)
    condition = logic_condition(controller) if controller else None
    out = []
    for conn in template.connections:
        if conn.when and conn.when != condition:
            continue
        out.append((conn, [e.role for e in (conn.a, conn.b) if e.role not in selected]))
    return out


def active_connections(template: CircuitTemplate, parts: list[SelectedPart],
                       controller: Component, allow_missing: bool = False) -> list[ConnectionSpec]:
    """Connections whose condition holds and whose roles were all selected.

    A missing optional/conditional role drops its wires. A missing required role is a
    CircuitError, unless `allow_missing` (Mode B), where its wires are skipped here.
    """
    active = []
    for conn, missing in _with_missing(template, parts, controller):
        if missing:
            # a role may be legitimately absent (optional / conditional); a required one is an error
            if not allow_missing and any(not _conditional(template, r) for r in missing):
                raise CircuitError(f"connection {conn.a}–{conn.b} needs unselected role(s) {missing}")
            continue
        active.append(conn)
    return active


def pin_needs(template: CircuitTemplate, parts: list[SelectedPart], controller: Component,
              allow_missing: bool = False) -> list[tuple[str, str]]:
    """Unique (net, kind) signal needs for pins.assign_pins, in template order."""
    needs: dict[str, str] = {}
    for conn in active_connections(template, parts, controller, allow_missing):
        for end in (conn.a, conn.b):
            if end.pin in SIGNAL_NEED_TOKENS:
                needs.setdefault(conn.net, SIGNAL_NEED_TOKENS[end.pin])
    return list(needs.items())


def _resolve(end: Endpoint, net: str, refs: dict[str, str], controller: Component,
             pin_map: dict[str, str]) -> tuple[str, str]:
    ref = refs[end.role]
    if end.pin in SIGNAL_NEED_TOKENS:
        if net not in pin_map:
            raise CircuitError(f"net {net} ({end}) has no assigned pin")
        return ref, pin_map[net]
    if end.pin.startswith("@"):
        return ref, rail_pin(controller, end.pin) or end.pin
    return ref, end.pin


def _known_pins(component: Component) -> set[str]:
    """Pin names in components.json (plus pins named in verified pin-list specs, e.g. ESP32 adc1_pins)."""
    return {p.name for p in component.pins} | PinCapabilities(component).signal_pins


def _resolve_or_reason(end: Endpoint, net: str, refs: dict[str, str], components: dict[str, Component],
                       pin_map: dict[str, str], unresolved_nets: dict[str, str]) -> tuple[str, str, str | None]:
    """(ref, pin, problem): problem is None when catalogue data resolves the endpoint."""
    ref, component = refs[end.role], components[end.role]
    if end.pin in SIGNAL_NEED_TOKENS:
        if net in pin_map:
            return ref, pin_map[net], None
        return ref, end.pin, unresolved_nets.get(net, f"no controller pin assigned to net {net}")
    if end.pin.startswith("@"):
        pin = rail_pin(component, end.pin)
        return (ref, pin, None) if pin else (ref, end.pin, f"{component.id} has no {end.pin} rail in components.json")
    if end.pin not in _known_pins(component):
        return ref, end.pin, f"{component.id} has no pin {end.pin!r} in components.json"
    return ref, end.pin, None


def build_circuit(template: CircuitTemplate, parts: list[SelectedPart], pin_map: dict[str, str],
                  catalogue: Catalogue | None = None, allow_unresolved: bool = False,
                  unresolved_nets: dict[str, str] | None = None) -> list[Connection]:
    """Resolve every active template connection to a `Connection` between refs and pins.

    With `allow_unresolved`, problems become unresolved connections (reasons from
    `unresolved_nets`, e.g. a missing I2C pin spec) instead of errors or guesses.
    """
    catalogue = catalogue or default_catalogue()
    selected = _by_role(parts)
    if not allow_unresolved:
        if CONTROLLER_ROLE not in selected:
            raise CircuitError("no controller selected")
        controller = catalogue.get(selected[CONTROLLER_ROLE].component_id)
        refs = {role: (p.ref or template.roles[role].ref) for role, p in selected.items()}
        connections = []
        for conn in active_connections(template, parts, controller):
            from_ref, from_pin = _resolve(conn.a, conn.net, refs, controller, pin_map)
            to_ref, to_pin = _resolve(conn.b, conn.net, refs, controller, pin_map)
            connections.append(Connection(from_ref=from_ref, from_pin=from_pin, to_ref=to_ref, to_pin=to_pin, net=conn.net))
        return connections

    unresolved_nets = unresolved_nets or {}
    controller = catalogue.get(selected[CONTROLLER_ROLE].component_id) if CONTROLLER_ROLE in selected else None
    components = {role: catalogue.get(p.component_id) for role, p in selected.items()}
    refs = {role: (selected[role].ref if role in selected else None) or spec.ref for role, spec in template.roles.items()}
    connections = []
    for conn, missing in _with_missing(template, parts, controller):
        required = [r for r in missing if not _conditional(template, r)]
        if missing and not required:
            continue  # optional part left out on purpose
        if required:
            ends = [(refs[e.role], e.pin, None) for e in (conn.a, conn.b)]
            problems = [f"no Tier A part selected for role {', '.join(required)}"]
        else:
            ends = [_resolve_or_reason(e, conn.net, refs, components, pin_map, unresolved_nets) for e in (conn.a, conn.b)]
            problems = list(dict.fromkeys(p for _, _, p in ends if p))
        (from_ref, from_pin, _), (to_ref, to_pin, _) = ends
        connections.append(Connection(from_ref=from_ref, from_pin=from_pin, to_ref=to_ref, to_pin=to_pin, net=conn.net,
                                      unresolved=bool(problems), reason="; ".join(problems) or None))
    return connections


def unknown_pins(connections: list[Connection], parts: list[SelectedPart],
                 catalogue: Catalogue | None = None) -> list[str]:
    """Endpoints whose pin is not defined in components.json (sorted, de-duplicated)."""
    catalogue = catalogue or default_catalogue()
    by_ref = {p.ref: catalogue.get(p.component_id) for p in parts if p.ref}
    problems = set()
    for conn in connections:
        for ref, pin in ((conn.from_ref, conn.from_pin), (conn.to_ref, conn.to_pin)):
            component = by_ref.get(ref)
            if component is None:
                problems.add(f"{ref}: no selected part with this ref")
                continue
            # pins named in verified pin-list specs (e.g. ESP32 adc1_pins) count as defined
            known = _known_pins(component)
            if pin not in known:
                what = f"rail {pin}" if pin.startswith("@") else f"pin {pin!r}"
                problems.add(f"{ref}.{pin}: {component.id} has no {what} in components.json")
    return sorted(problems)
