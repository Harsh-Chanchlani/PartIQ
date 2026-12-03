"""
Wokwi diagram.json from the generated circuit (Backend/data/wokwi_map.json).

The diagram is built from the SAME resolved circuit (and so the same pin map)
as the firmware. Each catalogue part maps to a Wokwi part type and pin names;
`type: null` parts are left out. Two data-driven tweaks handle substitutes:

  rewire: {"+": "driver_input", "-": "ground"}  e.g. the pump → an LED placed on
          the driver's input net (lit when the pump would run) and ground
  short:  [["TOP", "MID"]]                      e.g. the ECHO divider becomes a wire

The simulation shows the logic and firmware, not the real electrical behaviour;
`simulation_notes` says so and lists every substitute and omitted part.
"""

import json
import re
from functools import lru_cache
from pathlib import Path

from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.config import get_settings
from Backend.app.schemas import Connection, SelectedPart

DRIVER_CATEGORIES = {"mosfet", "mosfet_module"}
DRIVER_INPUT_PINS = ("G", "SIG", "IN")
ID_PREFIX = {
    "wokwi-potentiometer": "pot", "wokwi-resistor": "r", "wokwi-led": "led",
    "wokwi-hc-sr04": "sonar", "wokwi-pir-motion-sensor": "pir", "wokwi-buzzer": "bz",
}
GRID_LEFT, GRID_TOP, GRID_STEP = 320, -40, 110
DISCLAIMER = ("This Wokwi diagram simulates the firmware and logic only. It is not a full simulation of the real "
              "hardware: voltages, currents, the pump supply and the MOSFET are not modelled.")

Node = tuple[str, str]


class WokwiError(ValueError):
    """The diagram cannot be built (e.g. the controller has no Wokwi mapping)."""


@lru_cache
def load_wokwi_map(path: str | None = None) -> dict:
    """component_id → {type, pin_map, substitute, note, ...} from DATA_DIR/wokwi_map.json."""
    file = Path(path) if path else get_settings().data_dir / "wokwi_map.json"
    return json.loads(file.read_text(encoding="utf-8"))


def wokwi_pin(entry: dict, pin: str) -> str | None:
    """Catalogue pin → Wokwi pin via pin_map, then gpio_prefixes (GPIO32 → "32", A0 → "A0")."""
    if pin in entry.get("pin_map", {}):
        return entry["pin_map"][pin]
    for prefix, replacement in entry.get("gpio_prefixes", {}).items():
        match = re.fullmatch(rf"{re.escape(prefix)}(\d+)", pin)
        if match:
            return f"{replacement}{match.group(1)}"
    return None


class _Nets:
    """Union-find over ref.pin nodes."""

    def __init__(self, circuit: list[Connection]):
        self.parent: dict[Node, Node] = {}
        self.order: list[Node] = []  # first-appearance order keeps the output deterministic
        for c in circuit:
            self.union((c.from_ref, c.from_pin), (c.to_ref, c.to_pin))

    def find(self, node: Node) -> Node:
        if node not in self.parent:
            self.parent[node] = node
            self.order.append(node)
        while self.parent[node] != node:
            self.parent[node] = self.parent[self.parent[node]]
            node = self.parent[node]
        return node

    def union(self, a: Node, b: Node) -> None:
        self.parent[self.find(a)] = self.find(b)

    def known(self, node: Node) -> bool:
        return node in self.parent


def _colour(net_nodes: list[Node], ground: bool, controller_pins: set[str]) -> str:
    if ground:
        return "black"
    if controller_pins & {"3V3", "5V", "VIN"}:
        return "red"
    return "green"


def build_wokwi_diagram(parts: list[SelectedPart], circuit: list[Connection], board: str,
                        catalogue: Catalogue | None = None,
                        wokwi_map: dict | None = None) -> tuple[dict, list[str]]:
    """Return (diagram.json dict, simulation_notes)."""
    catalogue = catalogue or default_catalogue()
    wmap = wokwi_map or load_wokwi_map()
    by_ref = {p.ref: catalogue.get(p.component_id) for p in parts if p.ref}
    controller_ref = next((p.ref for p in parts if p.role == "controller"), None)
    if controller_ref is None or by_ref[controller_ref].id not in wmap or not wmap[by_ref[controller_ref].id].get("type"):
        raise WokwiError(f"controller {board!r} has no Wokwi board in wokwi_map.json")
    notes = [DISCLAIMER]

    # 1. Wokwi parts and ids (controller first, then template order)
    ids: dict[str, str] = {}
    counters: dict[str, int] = {}
    diagram_parts = []
    for i, part in enumerate(sorted(parts, key=lambda p: p.ref != controller_ref)):
        component = by_ref[part.ref]
        entry = wmap.get(component.id)
        if entry is None:
            notes.append(f"{part.ref} {component.name}: no Wokwi part mapped, left out of the simulation")
            continue
        if not entry.get("type"):
            notes.append(f"{part.ref} {component.name}: {entry.get('note') or 'not simulated'}")
            continue
        if part.ref == controller_ref:
            wid, top, left = entry.get("id", "board"), 0, 0
        else:
            prefix = ID_PREFIX.get(entry["type"], entry["type"].removeprefix("wokwi-").split("-")[0])
            counters[prefix] = counters.get(prefix, 0) + 1
            wid = f"{prefix}{counters[prefix]}"
            top, left = GRID_TOP + (len(diagram_parts) - 1) * GRID_STEP, GRID_LEFT
        ids[part.ref] = wid
        diagram_parts.append({"type": entry["type"], "id": wid, "top": top, "left": left,
                              "attrs": dict(entry.get("attrs", {}))})
        if entry.get("substitute"):
            notes.append(f"{part.ref} {component.name} is shown as a SUBSTITUTE ({entry['type']}): {entry.get('note', '')}".rstrip(": "))
        elif entry.get("note") and part.ref != controller_ref:
            notes.append(f"{part.ref} {component.name}: {entry['note']}")

    # 2. Nets, with shorts applied
    nets = _Nets(circuit)
    for ref, component in by_ref.items():
        for a, b in wmap.get(component.id, {}).get("short", []):
            if nets.known((ref, a)) or nets.known((ref, b)):
                nets.union((ref, a), (ref, b))
    controller_entry = wmap[by_ref[controller_ref].id]
    ground_node = next((n for n in nets.order if n[0] == controller_ref
                        and wokwi_pin(controller_entry, n[1]) and by_ref[controller_ref].pin(n[1]).kind == "gnd"), None)

    def driver_input_net(ref: str) -> Node | None:
        own = {nets.find((ref, p.name)) for p in by_ref[ref].pins if nets.known((ref, p.name))}
        for dref, driver in by_ref.items():
            if driver.category in DRIVER_CATEGORIES and any(
                    nets.known((dref, p.name)) and nets.find((dref, p.name)) in own for p in driver.pins):
                for pin in DRIVER_INPUT_PINS:
                    if nets.known((dref, pin)):
                        return nets.find((dref, pin))
        return None

    # 3. Endpoints per net: (net root, ref, wokwi "id:pin")
    endpoints: dict[Node, list[tuple[str, str]]] = {}
    rewired: list[tuple[Node, str, str]] = []
    for node in list(nets.order):
        ref, pin = node
        if ref not in ids:
            continue
        entry = wmap[by_ref[ref].id]
        target_pin = wokwi_pin(entry, pin)
        if target_pin is None:
            notes.append(f"{ref}.{pin}: Wokwi pin name not confirmed, left unconnected")
            continue
        rewire = entry.get("rewire", {}).get(pin)
        if rewire:
            net = driver_input_net(ref) if rewire == "driver_input" else (nets.find(ground_node) if ground_node else None)
            if net is None:
                notes.append(f"{ref}.{pin}: no {rewire.replace('_', ' ')} to connect the substitute to, left unconnected")
                continue
            rewired.append((net, ref, f"{ids[ref]}:{target_pin}"))
            continue
        endpoints.setdefault(nets.find(node), []).append((ref, f"{ids[ref]}:{target_pin}"))
    for net, ref, endpoint in rewired:  # substitutes join after the real endpoints of their net
        endpoints.setdefault(net, []).append((ref, endpoint))

    # 4. Connections: star to the controller where it is on the net, else a chain
    ctrl_id = ids[controller_ref]
    ground_pins = [v for k, v in controller_entry["pin_map"].items() if k == "GND" or k.startswith("GND_")]
    ground_root = nets.find(ground_node) if ground_node else None
    connections = [[f"{ctrl_id}:{board_pin}", f"$serialMonitor:{monitor_pin}", "", []]
                   for board_pin, monitor_pin in controller_entry.get("serial_monitor", {}).items()]
    for net, members in endpoints.items():
        ctrl = [e for r, e in members if r == controller_ref]
        others = [e for r, e in members if r != controller_ref]
        is_ground = net == ground_root
        colour = _colour([], is_ground, {e.split(":", 1)[1] for e in ctrl})
        if ctrl and is_ground:
            for i, endpoint in enumerate(others):
                connections.append([endpoint, f"{ctrl_id}:{ground_pins[i % len(ground_pins)]}", colour, []])
        elif ctrl:
            for endpoint in others:
                connections.append([endpoint, ctrl[0], colour, []])
        else:
            for a, b in zip(others, others[1:]):
                connections.append([a, b, "orange", []])

    diagram = {"version": 1, "author": "ProtoPilot", "editor": "wokwi",
               "parts": diagram_parts, "connections": connections, "dependencies": {}}
    return diagram, notes
