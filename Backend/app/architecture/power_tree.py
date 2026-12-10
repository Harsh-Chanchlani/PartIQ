"""
Power view: supply → regulator(s) → rails → consumers, with currents, budgets and supply checks.

Deterministic, from the circuit and catalogue specs only. It reuses the rule helpers instead of re-implementing them:

* current per consumer and capacity per rail use R09's spec fields and unit handling (`rules.LOAD_CURRENT`,
  `rules.SUPPLY_CAPACITY`, `rules.current_ma`), so the budget bar agrees with R09;
* the allowed supply range is `rules.supply_range` (R01's own logic) and the PASS/WARN/FAIL/UNKNOWN shown per
  consumer is R01's stored result for that part.

A value the catalogue does not have is reported as "UNKNOWN — missing <field> for <part>", never estimated; a
budget with any unknown consumer is labelled partial; battery life is computed only when everything is known.
A supply wired straight into a board's regulated rail pin (e.g. 4×AA into the Uno 5V pin) is flagged.
"""

from Backend.app.architecture.common import (
    CONVERTERS,
    SUPPLIES,
    Project,
    is_power_input,
    is_power_output,
    natural_key,
    spec_source,
    supply_voltage,
    volts_label,
)
from Backend.app.rules import LOAD_CURRENT, SUPPLY_CAPACITY, TOLERANCE_V, current_ma, spec_number, supply_range

TYPICAL_CURRENT = ("current_ma", "operating_current_ma", "rated_current_ma", "coil_current_ma", "rated_current")
MAX_CURRENT = ("current_max_ma", "current_peak_ma")
CAPACITY_MAH = ("capacity_mah",)
BATTERIES = {"battery", "battery_holder"}
# limit of a board's regulated rail pin when something feeds it from outside (spec fields, first present wins)
RAIL_PIN_LIMIT = {5.0: ("rail_5v_input_max", "usb_voltage_max"), 3.3: ("rail_3v3_input_max", "chip_supply_max")}
FLAG_RULE = "PWR_rail_pin_feed"
SUPPLY_KIND = {"battery": "battery", "battery_holder": "battery", "power_supply": "adapter", "solar_panel": "solar"}


def _unknown(field: str, component_id: str) -> str:
    return f"UNKNOWN — missing {field} for {component_id}"


def _current(component, names: tuple[str, ...]) -> dict | None:
    """{ma, field, source_file, source_page} of the first current spec present (units converted like R09)."""
    for name in names:
        value = current_ma(component, (name,))
        if value is not None:
            src = spec_source(component, (name,))
            return {"ma": round(value, 4), "field": name, "source_file": src["source_file"],
                    "source_page": src["source_page"], "verified": src["verified"]}
    return None


class _Builder:
    def __init__(self, project: Project):
        self.p = project
        self.nl = project.netlist
        self.rails: list[dict] = []
        self.flags: list[dict] = []
        self.visited_converters: set[str] = set()
        self.visited_nets: set = set()

    # ── pins ────────────────────────────────────────────────────────────────
    def _nodes(self, ref: str) -> list[tuple[str, str]]:
        return sorted((nd for nd in self.nl.parent if nd[0] == ref), key=lambda nd: natural_key(nd[1]))

    def outputs(self, ref: str):
        return [nd for nd in self._nodes(ref) if is_power_output(self.p, *nd)]

    def inputs(self, ref: str):
        return [nd for nd in self._nodes(ref) if is_power_input(self.p, *nd)]

    def is_converter(self, ref: str) -> bool:
        component = self.p.components.get(ref)
        return component is not None and (self.p.column(ref) == "controller" or component.category in CONVERTERS)

    # ── consumers ───────────────────────────────────────────────────────────
    def consumer(self, ref: str, pin: str, note: str | None = None) -> dict:
        component = self.p.components[ref]
        budget = _current(component, LOAD_CURRENT)
        low, high, chip_only, missing_fields = supply_range(component, pin)
        r01 = [c for c in self.p.checks if c.rule_id == "R01_supply_voltage" and ref in c.components]
        order = {"FAIL": 0, "WARN": 1, "UNKNOWN": 2, "PASS": 3}
        r01.sort(key=lambda c: order[c.status])
        return {
            "ref": ref, "component_id": component.id, "name": component.name, "pin": pin, "note": note,
            "regulator": self.is_converter(ref),
            "current": budget,
            "typical": _current(component, TYPICAL_CURRENT),
            "max": _current(component, MAX_CURRENT),
            "unknown": None if budget else _unknown(LOAD_CURRENT[0], component.id),
            "allowed": {"low": low, "high": high, "chip_only": chip_only,
                        "label": f"{low:g}–{high:g} V" + (" (chip limit)" if chip_only else "")}
            if low is not None and high is not None else
            {"low": low, "high": high, "chip_only": False,
             "label": _unknown(missing_fields[0] if missing_fields else "supply_max", component.id)},
            "r01": {"rule_id": r01[0].rule_id, "status": r01[0].status, "message": r01[0].message} if r01 else None,
        }

    # ── tree ────────────────────────────────────────────────────────────────
    def rail(self, net, source: tuple[str, str], supply_ref: str | None) -> dict:
        """A rail node for `net`, fed by `source`, with the regulators on it expanded below."""
        self.visited_nets.add(net)
        src_ref, src_pin = source
        src = self.p.components[src_ref]
        nominal, high, _ = supply_voltage(src, src_pin)
        battery = src.category in BATTERIES
        members = sorted(self.nl.members(net), key=lambda nd: (natural_key(nd[0]), nd[1]))
        consumers, children = [], []
        for ref, pin in members:
            if ref == src_ref or ref not in self.p.components:
                continue
            if is_power_input(self.p, ref, pin):
                consumers.append(self.consumer(ref, pin, "through VIN (onboard regulator)"
                                               if pin.upper() == "VIN" and self.is_converter(ref) else None))
                if self.is_converter(ref) and ref not in self.visited_converters:
                    children.append(self.regulator(ref, pin, bypass=False))
            elif is_power_output(self.p, ref, pin) and self.is_converter(ref):
                # a supply wired into a board's regulated output pin: it feeds that rail directly
                consumers.append(self.consumer(ref, pin, f"fed into its {pin} pin, bypassing its regulator"))
                self.flag_rail_pin(source, (ref, pin), net, nominal, high)
                if ref not in self.visited_converters:
                    children.append(self.regulator(ref, pin, bypass=True, skip_net=net))
        capacity = _current(src, SUPPLY_CAPACITY)
        rail_id = f"{src_ref}.{src_pin}"
        rail = {
            "id": rail_id, "net": self.nl.name(net), "source": {"ref": src_ref, "pin": src_pin, "name": src.name},
            "kind": "battery" if battery else "supply" if src_ref == supply_ref else "regulated",
            "volts": nominal, "volts_max": high,
            "label": ("VBAT" if battery else volts_label(nominal)) + f" ({src_ref}.{src_pin})",
            "consumers": consumers,
            "capacity": capacity,
            "capacity_unknown": None if capacity else _unknown(SUPPLY_CAPACITY[0], src.id),
            "children": [c["id"] for c in children],
        }
        self.rails.append(rail)
        return {"type": "rail", "id": rail_id, "label": rail["label"], "rail_id": rail_id, "children": children}

    def regulator(self, ref: str, fed_pin: str | None, bypass: bool, skip_net=None) -> dict:
        self.visited_converters.add(ref)
        component = self.p.components[ref]
        onboard = self.p.column(ref) == "controller"
        if fed_pin is None:
            note = "no supply in the design: powered from USB or an external supply"
        elif bypass:
            note = f"fed into the {fed_pin} pin: the onboard regulator is bypassed"
        else:
            note = f"fed through {fed_pin}" + (" (onboard regulator)" if onboard else "")
        children = []
        for out in self.outputs(ref):
            net = self.nl.net(out)
            if net == skip_net or net in self.visited_nets:
                continue
            children.append(self.rail(net, out, None))
        return {"type": "regulator", "id": f"reg:{ref}", "ref": ref, "component_id": component.id,
                "name": component.name, "onboard": onboard, "fed_pin": fed_pin, "bypassed": bypass, "note": note,
                "children": children}

    def supply(self, ref: str) -> dict:
        component = self.p.components[ref]
        outs = self.outputs(ref)
        nominal, high, missing_field = supply_voltage(component, outs[0][1] if outs else None)
        children = [self.rail(self.nl.net(o), o, ref) for o in outs if self.nl.net(o) not in self.visited_nets]
        return {"type": "supply", "id": f"supply:{ref}", "ref": ref, "component_id": component.id,
                "name": component.name, "kind": SUPPLY_KIND.get(component.category, "supply"),
                "volts": nominal, "volts_max": high,
                "volts_label": volts_label(nominal) if nominal is not None else _unknown(
                    "nominal_voltage", component.id),
                "volts_max_unknown": _unknown(missing_field, component.id) if missing_field else None,
                "note": None if outs else "not wired to anything", "children": children}

    # ── flags ───────────────────────────────────────────────────────────────
    def flag_rail_pin(self, source, rail_pin, net, supply_nominal, supply_max) -> None:
        src_ref, src_pin = source
        board_ref, board_pin = rail_pin
        src, board = self.p.components[src_ref], self.p.components[board_ref]
        try:
            rail_v = board.pin(board_pin).voltage
        except KeyError:
            rail_v = None
        limits, missing = [], []
        fields = RAIL_PIN_LIMIT.get(round(rail_v, 1)) if rail_v is not None else None
        if fields:
            value, _ = spec_number(board, fields)
            if value is None:
                missing.append(_unknown(fields[-1], board.id))
            else:
                limits.append((value, f"{board_ref} {board_pin} pin limit ({spec_source(board, fields)['field']})"))
        else:
            missing.append(f"UNKNOWN — no rail voltage for {board.id} pin {board_pin}")
        for ref, pin in sorted(self.nl.members(net)):
            if ref in (src_ref, board_ref) or ref not in self.p.components or not is_power_input(self.p, ref, pin):
                continue
            _, high, chip_only, _ = supply_range(self.p.components[ref], pin)
            if high is not None:
                limits.append((high, f"{ref} supply max{' (chip limit)' if chip_only else ''}"))
        kind = "battery" if src.category in BATTERIES else "supply"
        what = f"{src_ref} ({src.name}) is wired to {board_ref}.{board_pin}, a regulated rail pin"
        refs = [src_ref, board_ref]
        if supply_max is None:
            status, message = "UNKNOWN", f"{what}; {_unknown('voltage_max', src.id)}, so it cannot be compared"
        elif not limits:
            status, message = "UNKNOWN", f"{what}; " + "; ".join(missing or ["no limit known for this rail"])
        else:
            limit, why = min(limits)
            if supply_max > limit + TOLERANCE_V:
                status = "FAIL"
                message = f"{what}: {kind} max {supply_max:g} V exceeds {limit:g} V ({why})"
            else:
                status = "WARN"
                message = f"{what}: {supply_max:g} V is within {limit:g} V ({why}), but it bypasses the board's regulator"
        self.flags.append({"rule_id": FLAG_RULE, "status": status, "refs": refs, "message": message,
                           "fix": f"feed {board_ref} through VIN / the barrel jack, or add a regulator",
                           "missing": missing})


def _totals(rail: dict, rails: dict[str, dict], seen: set | None = None) -> tuple[float, list[str]]:
    """Known current drawn from a rail (its consumers + the rails below its regulators) and what is unknown."""
    seen = seen if seen is not None else set()
    if rail["id"] in seen:
        return 0.0, []
    seen.add(rail["id"])
    total, unknown = 0.0, []
    for c in rail["consumers"]:
        if c["current"]:
            total += c["current"]["ma"]
        else:
            unknown.append(c["unknown"])
    for child in rail["children"]:
        for sub in child_rails(child, rails):
            t, u = _totals(sub, rails, seen)
            total, unknown = total + t, unknown + u
    return total, unknown


def child_rails(regulator_id: str, rails: dict[str, dict]) -> list[dict]:
    return [r for r in rails.values() if r.get("_parent") == regulator_id]


def build_power_tree(project: Project) -> dict:
    b = _Builder(project)
    tree = []
    supplies = sorted((r for r, c in project.components.items() if c.category in SUPPLIES), key=natural_key)
    for ref in supplies:
        tree.append(b.supply(ref))
    for ref in sorted(project.components, key=natural_key):  # boards / converters no supply in the design feeds
        if b.is_converter(ref) and ref not in b.visited_converters and (b.outputs(ref) or b.inputs(ref)):
            fed = [nd for nd in b.inputs(ref) if b.nl.net(nd) in b.visited_nets]
            if fed:
                continue
            tree.append({"type": "external", "id": f"external:{ref}", "label": "USB or external supply",
                         "note": "not part of the design: no supply is wired to this board, so its input is unchecked",
                         "children": [b.regulator(ref, None, bypass=False)]})

    # link rails to the regulator that feeds them, then total each rail (its subtree)
    rails = {r["id"]: r for r in b.rails}

    def walk(node: dict, parent_reg: str | None):
        if node["type"] == "rail":
            rails[node["rail_id"]]["_parent"] = parent_reg
        for child in node.get("children", []):
            walk(child, node["id"] if node["type"] == "regulator" else parent_reg)
    for root in tree:
        walk(root, None)
    for rail in rails.values():
        rail["children"] = [c for c in rail["children"]]
        total, unknown = _totals(rail, rails)
        rail["budget"] = {
            "known_ma": round(total, 4), "partial": bool(unknown), "unknown": sorted(set(unknown)),
            "capacity_ma": rail["capacity"]["ma"] if rail["capacity"] else None,
            "over": bool(rail["capacity"] and total > rail["capacity"]["ma"]),
        }
    for rail in rails.values():
        rail.pop("_parent", None)

    battery_life = []
    for ref in supplies:
        component = project.components[ref]
        if component.category not in BATTERIES:
            continue
        own = [r for r in rails.values() if r["source"]["ref"] == ref]
        total = sum(r["budget"]["known_ma"] for r in own)
        missing = sorted({u for r in own for u in r["budget"]["unknown"]})
        cap = spec_source(component, CAPACITY_MAH)
        if cap is None:
            missing.insert(0, _unknown(CAPACITY_MAH[0], component.id))
        if not own:
            missing.append(f"{ref} feeds no consumer in the circuit")
        if missing or total <= 0:
            battery_life.append({"ref": ref, "name": component.name, "possible": False,
                                 "message": "cannot estimate: " + "; ".join(missing or ["no known load"]),
                                 "missing": missing})
            continue
        hours = float(cap["value"]) / total
        battery_life.append({"ref": ref, "name": component.name, "possible": True, "capacity_mah": cap["value"],
                             "capacity_source": cap, "total_ma": round(total, 4), "hours": round(hours, 2),
                             "formula": f"{cap['value']:g} mAh ÷ {total:g} mA = {hours:.2f} h (ideal; no derating)"})

    r09 = [c.model_dump(mode="json") for c in project.checks if c.rule_id == "R09_power_budget"]
    power_rules = ("R01_supply_voltage", "R04_driver_rating", "R06_common_ground", "R09_power_budget")
    review = [{"rule_id": c.rule_id, "status": c.status, "refs": c.components, "message": c.message, "fix": c.fix}
              for c in project.checks if c.rule_id in power_rules and c.status != "PASS"]
    review += [{k: f[k] for k in ("rule_id", "status", "refs", "message", "fix")} for f in b.flags]
    order = {"FAIL": 0, "WARN": 1, "UNKNOWN": 2}
    review.sort(key=lambda r: (order.get(r["status"], 3), r["rule_id"]))
    return {"tree": tree, "rails": sorted(rails.values(), key=lambda r: natural_key(r["id"])), "flags": b.flags,
            "battery_life": battery_life, "r09": r09, "review": review}
