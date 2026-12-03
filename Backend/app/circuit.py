"""
Circuit building: template connections → concrete ref.pin `Connection`s.

`role.PIN` becomes `<ref>.PIN`; `@ADC/@DIN/@DOUT` come from the pin map
(keyed by net); `@VLOGIC/@5V/@GND` are looked up in the controller's pins.
A rail the catalogue does not define keeps its token (e.g. "@GND") and is
reported by `unknown_pins`, never guessed.
"""

from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.pins import SIGNAL_NEED_TOKENS, PinCapabilities, logic_condition, rail_pin
from Backend.app.projects import CONTROLLER_ROLE, ConnectionSpec, Endpoint, ProjectTemplate
from Backend.app.schemas import Component, Connection, SelectedPart


class CircuitError(ValueError):
    """The template cannot be wired with the selected parts."""


def _by_role(parts: list[SelectedPart]) -> dict[str, SelectedPart]:
    return {p.role: p for p in parts}


def active_connections(template: ProjectTemplate, parts: list[SelectedPart],
                       controller: Component) -> list[ConnectionSpec]:
    """Connections whose condition holds and whose roles were all selected."""
    selected = _by_role(parts)
    condition = logic_condition(controller)
    active = []
    for conn in template.connections:
        if conn.when and conn.when != condition:
            continue
        missing = [e.role for e in (conn.a, conn.b) if e.role not in selected]
        if missing:
            # a role may be legitimately absent (optional / conditional); a required one is an error
            if any(not (template.roles[r].optional_if or template.roles[r].when) for r in missing):
                raise CircuitError(f"connection {conn.a}–{conn.b} needs unselected role(s) {missing}")
            continue
        active.append(conn)
    return active


def pin_needs(template: ProjectTemplate, parts: list[SelectedPart], controller: Component) -> list[tuple[str, str]]:
    """Unique (net, kind) signal needs for pins.assign_pins, in template order."""
    needs: dict[str, str] = {}
    for conn in active_connections(template, parts, controller):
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


def build_circuit(template: ProjectTemplate, parts: list[SelectedPart], pin_map: dict[str, str],
                  catalogue: Catalogue | None = None) -> list[Connection]:
    """Resolve every active template connection to a `Connection` between refs and pins."""
    catalogue = catalogue or default_catalogue()
    selected = _by_role(parts)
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
            known = {p.name for p in component.pins} | PinCapabilities(component).signal_pins
            if pin not in known:
                what = f"rail {pin}" if pin.startswith("@") else f"pin {pin!r}"
                problems.add(f"{ref}.{pin}: {component.id} has no {what} in components.json")
    return sorted(problems)
