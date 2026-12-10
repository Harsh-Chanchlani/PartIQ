"""
Block diagram: inputs → controller → drivers → outputs, the power source on top.

Built from the circuit (connections), the selected parts and their catalogue entries; nothing comes from the LLM.

* Columns come from catalogue categories (`common.column_of`). Drivers (transistor, MOSFET, relay module, motor
  driver, level shifter) sit between the controller and the load they switch, on the load's row.
* Passives (resistors, capacitors, diodes) are badges on the edge their wires belong to: a resistor between two
  signal nets joins them into one edge (GPIO → 220 Ω → gate is one controller → driver edge); a pull-down or a
  flyback diode that also touches ground or a supply is a badge on the signal edge it touches.
* Breadboard and jumpers are omitted and listed in `build_materials`.
* Edge types come from pin kinds, interfaces and nets (`common.signal_type`); power edges are separate, ground is
  implied (legend note).
* Positions are a pure function of the input (refs sorted naturally), so the same project always lays out the same.
"""

from collections import defaultdict

from Backend.app.architecture.common import (
    Project,
    is_power_input,
    is_power_output,
    natural_key,
    net_class,
    signal_type,
    supply_voltage,
    volts_label,
)
from Backend.app.rules import spec_number

COLUMN_X = {"input": 0, "controller": 300, "driver": 580, "output": 860}
ROW = 100  # vertical pitch between nodes in a column
POWER_Y = -150  # the power row above the controller
NODE_WIDTH = 230
OFF_ROW_GAP = 70  # gap above the row of AI-suggested parts that are not wired
DOMAIN_KEYS = {5.0: "5v", 3.3: "3v3"}


def _domain(volts: float | None, battery: bool = False) -> dict:
    if volts is None:
        return {"key": "unknown", "volts": None, "label": "V unknown"}
    key = "battery" if battery else DOMAIN_KEYS.get(round(volts, 1), "other")
    return {"key": key, "volts": volts, "label": f"{volts:g} V battery" if battery else f"{volts:g} V"}


class _UnionFind:
    def __init__(self):
        self.parent: dict = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:  # deterministic root: the smaller key wins
            lo, hi = sorted((ra, rb))
            self.parent[hi] = lo


def build_block_diagram(project: Project, off_catalogue: list[dict] | None = None) -> dict:
    nl = project.netlist
    controller_ref = project.controller_ref
    off_catalogue = off_catalogue or []

    refs = sorted({p.ref for p in project.parts if p.ref}, key=natural_key)
    columns = {ref: project.column(ref) for ref in refs}
    passives = [r for r in refs if columns[r] == "passive"]
    build = [r for r in refs if columns[r] == "build"]
    node_refs = [r for r in refs if columns[r] not in ("passive", "build")]

    # nets of the resolved circuit, classified; signal nets joined through series passives
    nets = sorted(nl.nets, key=lambda n: (n[0], n[1]))
    klass = {net: net_class(project, net) for net in nets}
    uf = _UnionFind()
    for net in nets:
        uf.find(net)
    passive_nets: dict[str, list] = {}
    for ref in passives:
        touched = sorted({nl.net(node) for node in nl.parent if node[0] == ref})
        passive_nets[ref] = touched
        signal = [n for n in touched if klass[n] == "signal"]
        for a, b in zip(signal, signal[1:]):
            uf.union(a, b)
    groups: dict = defaultdict(list)
    for net in nets:
        groups[uf.find(net)].append(net)

    edges: dict[str, dict] = {}

    def add_edge(source: str, target: str, kind: str, net_label: str, label: str | None = None) -> str:
        edge_id = f"{kind}:{source}->{target}"
        edge = edges.setdefault(edge_id, {"id": edge_id, "source": source, "target": target, "kind": kind,
                                          "label": label or kind, "nets": [], "badges": []})
        if net_label and net_label not in edge["nets"]:
            edge["nets"].append(net_label)
        return edge_id

    group_edges: dict = defaultdict(list)  # group root → edge ids (for passive badges)
    flow_rank = {"input": 0, "controller": 1, "driver": 2, "output": 3, "power": 4}

    # signal edges, one per (controller | driver | part) pair on a joined signal net
    for root, members in sorted(groups.items()):
        if any(klass[n] != "signal" for n in members):
            continue
        label = "/".join(sorted({nl.name(n) for n in members}))
        nodes = sorted({node for n in members for node in nl.members(n) if node[0] in node_refs},
                       key=lambda nd: (natural_key(nd[0]), nd[1]))
        refs_here = sorted({nd[0] for nd in nodes}, key=natural_key)
        if len(refs_here) < 2:
            continue
        if controller_ref in refs_here:
            cpin = next(nd[1] for nd in nodes if nd[0] == controller_ref)
            for ref in refs_here:
                if ref == controller_ref:
                    continue
                ppin = next(nd[1] for nd in nodes if nd[0] == ref)
                kind = signal_type(project, cpin, project.components.get(ref), ppin, label)
                src, dst = (ref, controller_ref) if columns[ref] == "input" else (controller_ref, ref)
                group_edges[root].append(add_edge(src, dst, kind, label))
            continue
        drivers = [r for r in refs_here if columns[r] == "driver"]
        if drivers:
            for drv in drivers:
                for ref in refs_here:
                    if ref != drv and ref not in drivers:
                        group_edges[root].append(add_edge(drv, ref, "switched", label))
            continue
        ordered = sorted(refs_here, key=lambda r: (flow_rank.get(columns[r], 5), natural_key(r)))
        for ref in ordered[1:]:
            group_edges[root].append(add_edge(ordered[0], ref, "direct", label))

    # power edges: from each supply pin on a net to each pin that takes power from it
    power_edges: dict = defaultdict(list)
    for net in nets:
        if klass[net] != "power":
            continue
        members = sorted(nl.members(net), key=lambda nd: (natural_key(nd[0]), nd[1]))
        sources = [nd for nd in members if nd[0] in node_refs and is_power_output(project, *nd)]
        sinks = [nd for nd in members if nd[0] in node_refs and is_power_input(project, *nd)]
        volts = nl.net_voltage(net)
        if volts is None:  # a supply's own rating when its pin has no catalogue voltage
            for src in sources:
                component = project.components.get(src[0])
                if component is not None:
                    volts = supply_voltage(component, src[1])[0]
                    if volts is not None:
                        break
        for src in sources:
            for dst in sinks:
                if dst[0] != src[0]:
                    power_edges[net].append(add_edge(src[0], dst[0], "power", nl.name(net), volts_label(volts)))

    # passives → badges on the edges of the net they belong to
    unplaced = []
    for ref in passives:
        touched = passive_nets[ref]
        target_ids: list[str] = []
        signal_roots = sorted({uf.find(n) for n in touched if klass[n] == "signal"})
        for root in signal_roots:
            target_ids += group_edges.get(root, [])
        if not target_ids:
            for n in touched:
                target_ids += power_edges.get(n, [])
        badge = {"ref": ref, "component_id": project.part_by_ref[ref].component_id, "name": project.name(ref)}
        for edge_id in dict.fromkeys(target_ids):
            edges[edge_id]["badges"].append(badge)
        if not target_ids:
            unplaced.append({**badge, "reason": "its wires are unresolved or reach no other part"})

    # unresolved wires (catalogue data could not build them): dashed edges, never a real signal type
    for conn in project.circuit:
        if not conn.unresolved:
            continue
        a, b = conn.from_ref, conn.to_ref
        if a in node_refs and b in node_refs and a != b:
            src, dst = (a, b) if flow_rank.get(columns[a], 5) <= flow_rank.get(columns[b], 5) else (b, a)
            edge_id = add_edge(src, dst, "unresolved", conn.net, "unresolved")
            if conn.reason and conn.reason not in edges[edge_id].get("reasons", []):
                edges[edge_id].setdefault("reasons", []).append(conn.reason)

    # nodes
    nodes: dict[str, dict] = {}
    by_part = project.part_by_ref
    for ref in node_refs:
        component = project.components.get(ref)
        part = by_part[ref]
        net_names = sorted({nl.name(nl.net(nd)) for nd in nl.parent if nd[0] == ref}
                           | {c.net for c in project.circuit if c.unresolved and ref in (c.from_ref, c.to_ref)})
        nodes[ref] = {
            "id": ref, "ref": ref, "component_id": part.component_id, "name": project.name(ref),
            "category": component.category if component else None, "column": columns[ref],
            "domain": _node_domain(project, ref, groups, uf),
            "provenance": part.provenance, "ai_suggested": part.provenance == "AI_SUGGESTED" or component is None,
            "off_catalogue": False, "in_catalogue": component is not None,
            "status": project.checks_for(ref), "nets": net_names, "position": {"x": 0, "y": 0},
        }
    wired = {e["source"] for e in edges.values()} | {e["target"] for e in edges.values()}
    for item in off_catalogue:
        ref = item.get("ref") or item.get("generic_name")
        nodes[ref] = {
            "id": ref, "ref": item.get("ref"), "component_id": None, "name": item.get("generic_name", ref),
            "category": None, "column": "off_catalogue", "domain": _domain(None), "provenance": "AI_SUGGESTED",
            "ai_suggested": True, "off_catalogue": True, "in_catalogue": False, "status": [], "nets": [],
            "function": item.get("function"), "position": {"x": 0, "y": 0},
        }

    _layout(nodes, list(edges.values()), controller_ref, wired)
    ordered_edges = sorted(edges.values(), key=lambda e: (e["kind"] == "power", natural_key(e["source"]),
                                                          natural_key(e["target"]), e["kind"]))
    return {
        "nodes": sorted(nodes.values(), key=lambda n: (n["position"]["y"], n["position"]["x"], natural_key(n["id"]))),
        "edges": ordered_edges,
        "build_materials": [{"ref": r, "component_id": by_part[r].component_id, "name": project.name(r)} for r in build],
        "unplaced_passives": unplaced,
        "legend": {"ground": "Ground connections are implied: every part shares the controller's GND.",
                   "domains": {"5v": "5 V", "3v3": "3.3 V", "battery": "battery voltage", "other": "other voltage",
                               "unknown": "voltage unknown (catalogue data missing)"}},
        "controller_ref": controller_ref,
    }


def _node_domain(project: Project, ref: str, groups: dict, uf: _UnionFind) -> dict:
    """Voltage domain of a node: a supply's output, the controller's logic level, the net on a part's supply pin,
    else the logic level it is driven at (a signal path to the controller). Unknown stays unknown."""
    nl, component = project.netlist, project.components.get(ref)
    if component is None:
        return _domain(None)
    column = project.column(ref)
    if column == "controller":
        return _domain(spec_number(component, ("logic_voltage",))[0])
    if column == "power":
        outputs = [nd for nd in sorted(nl.parent) if nd[0] == ref and is_power_output(project, *nd)]
        pin = outputs[0][1] if outputs else None
        volts = supply_voltage(component, pin)[0]
        return _domain(volts, battery=component.category in ("battery", "battery_holder"))
    supply_pins = [nd for nd in sorted(nl.parent) if nd[0] == ref and is_power_input(project, *nd)]
    for nd in supply_pins:
        volts = nl.net_voltage(nl.net(nd))
        if volts is not None:
            return _domain(volts)
    for pin in component.pins:
        if pin.kind == "power_in" and pin.voltage is not None:
            return _domain(pin.voltage)
    controller_nodes = set(nl.controller_signal_nodes())
    for nd in sorted(n for n in nl.parent if n[0] == ref):
        root = uf.find(nl.net(nd))
        if any(m in controller_nodes for net in groups.get(root, []) for m in nl.members(net)):
            return _domain(nl.logic_voltage())
    return _domain(None)


def _layout(nodes: dict[str, dict], edges: list[dict], controller_ref: str | None, wired: set[str]) -> None:
    """Deterministic positions: columns by role, rows in natural ref order, drivers on their load's row."""
    def place(ref: str, x: float, y: float) -> None:
        nodes[ref]["position"] = {"x": x, "y": y}

    by_col: dict[str, list[str]] = defaultdict(list)
    for ref, node in nodes.items():
        by_col[node["column"]].append(ref)
    for col in by_col:
        by_col[col].sort(key=natural_key)

    loads = defaultdict(list)  # driver → outputs it switches
    for e in edges:
        if e["kind"] != "power" and nodes.get(e["source"], {}).get("column") == "driver" \
                and nodes.get(e["target"], {}).get("column") == "output":
            loads[e["source"]].append(e["target"])
    outputs = []
    for drv in by_col["driver"]:
        outputs += [o for o in sorted(loads[drv], key=natural_key) if o not in outputs]
    outputs += [o for o in by_col["output"] if o not in outputs]

    for i, ref in enumerate(by_col["input"]):
        place(ref, COLUMN_X["input"], i * ROW)
    row_of = {}
    for i, ref in enumerate(outputs):
        place(ref, COLUMN_X["output"], i * ROW)
        row_of[ref] = i
    taken, next_free = set(), len(outputs)
    for drv in by_col["driver"]:
        rows = [row_of[o] for o in loads[drv] if o in row_of]
        row = min(rows) if rows else None
        if row is None or row in taken:
            row = max([next_free, *[r + 1 for r in taken]])
            next_free = row + 1
        taken.add(row)
        place(drv, COLUMN_X["driver"], row * ROW)
    rows_used = max(len(by_col["input"]), len(outputs), max(taken) + 1 if taken else 0, 1)
    for i, ref in enumerate(by_col["controller"]):
        place(ref, COLUMN_X["controller"], (rows_used - 1) * ROW / 2 + i * ROW)
    for i, ref in enumerate(by_col["power"]):
        place(ref, COLUMN_X["controller"] + (i - (len(by_col["power"]) - 1) / 2) * (NODE_WIDTH + 40), POWER_Y)
    bottom = rows_used * ROW + OFF_ROW_GAP
    for i, ref in enumerate(by_col["off_catalogue"]):
        place(ref, i * (NODE_WIDTH + 40), bottom)

