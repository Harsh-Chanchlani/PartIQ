"""
Rule-based compatibility checks. Deterministic, catalogue specs only, no LLM.

A rule is `fn(circuit, parts, ctx) -> list[CheckResult]`, registered with
`@rule("R0x_name")`. `parts` maps ref → Component; `ctx` carries `wifi` (bool)
and optionally `controller_ref`. `run_checks` runs every rule and turns an
exception inside a rule into an UNKNOWN result, never a crash.

Missing data is never a PASS: a rule that needs a spec the catalogue does not
have returns UNKNOWN with "missing spec: <field> on <ref> (<id>)".

Connections marked `unresolved` (catalogue data could not build them) are left
out of the netlist, so a guessed wire can never make a rule pass; R13 reports
them and `design_status` turns the design into NEEDS_HUMAN_REVIEW.

Spec fields read (first one present wins):
"""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from Backend.app.pins import PinCapabilities
from Backend.app.schemas import CheckResult, Component, Connection, Pin

SUPPLY_MIN, SUPPLY_MAX = ("supply_min",), ("supply_max",)
VIN_MIN, VIN_MAX = ("vin_min",), ("vin_max",)  # board VIN input range (Uno 7–12 V); used for a pin named VIN
VIN_PINS = {"VIN", "VSYS"}  # VSYS: the Raspberry Pi Pico's supply input (its vin_min/vin_max)
# a motor driver's motor-supply pin (L298N 12V/VS, TB6612 VM) is checked against the motor range, never the logic range
MOTOR_SUPPLY_MIN, MOTOR_SUPPLY_MAX = ("motor_supply_min",), ("motor_supply_max",)
MOTOR_SUPPLY_PINS = {"VM", "VS", "VMOT", "12V"}
MOTOR_DRIVERS = {"motor_driver"}
# the bare chip's range (e.g. ESP32 3.0–3.6 V, SSD1306 logic 1.65–3.3 V): used only when the part's own range is
# missing; out of range is a WARN, not a FAIL, because a module may regulate its chip from a higher rail
CHIP_SUPPLY_MIN, CHIP_SUPPLY_MAX = ("chip_supply_min", "logic_supply_min"), ("chip_supply_max", "logic_supply_max")
LOAD_CURRENT = ("rated_current_ma", "operating_current_ma", "coil_current_ma", "current_max_ma", "current_ma",
                "rated_current")
SUPPLY_CAPACITY = ("max_current_a", "output_current_max", "max_current_ma")
DRIVER_CURRENT = ("max_current_a", "id_max_a")
GATE_THRESHOLD = ("vgs_th_max",)
GPIO_MAX_CURRENT = ("gpio_max_current_ma",)
GPIO_TYPICAL_CURRENT = ("gpio_source_current_typical_ma",)  # a typical value, not a limit
GPIO_SAFE_MA = 20.0  # used as the limit when only the typical source current is known (above it: WARN)
OUTPUT_HIGH = {"digital_out": ("output_high_v",), "analog_out": ("output_max_v", "output_high_v")}
DIVIDER_RATIO = (("r_top_ohm",), ("r_bottom_ohm",))
__doc__ += "\n".join(f"    {n}: {', '.join(f)}" for n, f in [
    ("supply range", SUPPLY_MIN + SUPPLY_MAX + VIN_MIN + VIN_MAX),
    ("motor supply range (motor drivers)", MOTOR_SUPPLY_MIN + MOTOR_SUPPLY_MAX), ("chip supply range (WARN only)",
     CHIP_SUPPLY_MIN + CHIP_SUPPLY_MAX), ("load current", LOAD_CURRENT),
    ("supply capacity", SUPPLY_CAPACITY), ("driver current", DRIVER_CURRENT),
    ("gate threshold", GATE_THRESHOLD), ("GPIO current", GPIO_MAX_CURRENT + GPIO_TYPICAL_CURRENT),
    ("output voltage", OUTPUT_HIGH["analog_out"]), ("divider", DIVIDER_RATIO[0] + DIVIDER_RATIO[1]),
    ("flyback", ("has_flyback",)), ("required pins", ("required_pins",)),
])

INDUCTIVE = {"pump", "motor", "relay_coil", "relay_module"}
DRIVERS = {"mosfet", "mosfet_module"}
PASSIVE = {"resistor", "diode", "breadboard", "jumper_set"}
SIGNAL_KINDS = {"gpio", "adc", "pwm", "digital_in", "digital_out", "analog_out"}
LEVEL_SHIFTERS = {"level_shifter"}  # their low side is at the controller's level by design
TOLERANCE_V = 0.05
DesignStatus = Literal["OK", "NEEDS_HUMAN_REVIEW"]

Rule = Callable[[list[Connection], dict[str, Component], dict], list[CheckResult]]
RULES: dict[str, Rule] = {}


def rule(rule_id: str) -> Callable[[Rule], Rule]:
    """Register a rule under `rule_id` (e.g. "R01_supply_voltage")."""
    def register(fn: Rule) -> Rule:
        if rule_id in RULES:
            raise ValueError(f"duplicate rule id {rule_id}")
        RULES[rule_id] = fn
        fn.rule_id = rule_id
        return fn
    return register


def run_checks(circuit: list[Connection], parts: dict[str, Component], ctx: dict | None = None) -> list[CheckResult]:
    """Run every registered rule; a crashing rule yields UNKNOWN with the error message."""
    ctx = dict(ctx or {})
    results: list[CheckResult] = []
    for rule_id, fn in RULES.items():
        try:
            results.extend(fn(circuit, parts, ctx))
        except Exception as exc:  # one broken rule must not hide the others
            results.append(CheckResult(rule_id=rule_id, status="UNKNOWN", components=[],
                                       message=f"rule error: {type(exc).__name__}: {exc}"))
    return results


def design_status(results: list[CheckResult]) -> DesignStatus:
    """NEEDS_HUMAN_REVIEW when any connection could not be resolved from catalogue data (R13 WARN)."""
    review = any(r.rule_id == "R13_unresolved_connections" and r.status == "WARN" for r in results)
    return "NEEDS_HUMAN_REVIEW" if review else "OK"


# ── helpers ──────────────────────────────────────────────────────────────────
Node = tuple[str, str]  # (ref, pin)


def _result(rule_id: str, status: str, refs, message: str, fix: str | None = None) -> CheckResult:
    return CheckResult(rule_id=rule_id, status=status, components=sorted(set(refs)), message=message, fix=fix)


def missing(field_names: tuple[str, ...], ref: str, component: Component) -> str:
    return f"missing spec: {field_names[0]} on {ref} ({component.id})"


def spec_number(component: Component, names: tuple[str, ...]) -> tuple[float | None, str | None]:
    """First numeric spec among `names` → (value, unit)."""
    for name in names:
        spec = component.specs.get(name)
        if spec and isinstance(spec.value, (int, float)) and not isinstance(spec.value, bool):
            return float(spec.value), spec.unit
    return None, None


def spec_flag(component: Component, name: str) -> bool | None:
    spec = component.specs.get(name)
    return spec.value if spec and isinstance(spec.value, bool) else None


def to_ma(value: float, unit: str | None, field_name: str = "") -> float:
    unit = (unit or "").strip()
    if unit == "A" or (not unit and field_name.endswith("_a")):
        return value * 1000
    if unit in ("µA", "uA"):
        return value / 1000
    return value  # mA, or unit-less *_ma fields


def current_ma(component: Component, names: tuple[str, ...]) -> float | None:
    for name in names:
        value, unit = spec_number(component, (name,))
        if value is not None:
            return to_ma(value, unit, name)
    return None


@dataclass
class Netlist:
    """Electrical nets from connections (union-find over ref.pin nodes)."""

    circuit: list[Connection]
    parts: dict[str, Component]
    ctx: dict
    parent: dict[Node, Node] = field(default_factory=dict)

    def __post_init__(self):
        for c in self.circuit:
            if c.unresolved:
                continue  # never treat a guessed wire as real
            self._union((c.from_ref, c.from_pin), (c.to_ref, c.to_pin))
        self.nets: dict[Node, set[Node]] = defaultdict(set)
        for node in self.parent:
            self.nets[self._find(node)].add(node)

    def _find(self, node: Node) -> Node:
        self.parent.setdefault(node, node)
        while self.parent[node] != node:
            self.parent[node] = self.parent[self.parent[node]]
            node = self.parent[node]
        return node

    def _union(self, a: Node, b: Node) -> None:
        self.parent[self._find(a)] = self._find(b)

    # lookups
    def net(self, node: Node) -> Node | None:
        return self._find(node) if node in self.parent else None

    def members(self, net: Node) -> set[Node]:
        return self.nets.get(net, set())

    def name(self, net: Node) -> str:
        members = self.members(net)
        labels = sorted({c.net for c in self.circuit if (c.from_ref, c.from_pin) in members})
        return "/".join(labels) or f"{net[0]}.{net[1]}"

    def pin(self, node: Node) -> Pin | None:
        component = self.parts.get(node[0])
        if component is None:
            return None
        try:
            return component.pin(node[1])
        except KeyError:
            return None

    def kind(self, node: Node) -> str | None:
        pin = self.pin(node)
        return pin.kind if pin else None

    def used_refs(self) -> set[str]:
        return {ref for ref, _ in self.parent}

    @property
    def controller_ref(self) -> str | None:
        ref = self.ctx.get("controller_ref")
        if ref:
            return ref
        return next((r for r in sorted(self.used_refs()) if r in self.parts
                     and self.parts[r].category == "microcontroller"), None)

    @property
    def controller(self) -> Component | None:
        return self.parts.get(self.controller_ref) if self.controller_ref else None

    def logic_voltage(self) -> float | None:
        return spec_number(self.controller, ("logic_voltage",))[0] if self.controller else None

    def controller_signal_nodes(self) -> list[Node]:
        """Controller pins in the circuit that are signal pins (not rails or ground)."""
        ref = self.controller_ref
        caps = PinCapabilities(self.controller) if self.controller else None
        nodes = []
        for node in self.parent:
            if node[0] != ref:
                continue
            kind = self.kind(node)
            if kind in SIGNAL_KINDS or (kind is None and caps and node[1] in caps.signal_pins):
                nodes.append(node)
        return sorted(nodes)

    def net_voltage(self, net: Node) -> float | None:
        """Voltage a net is driven to: a power_out pin's voltage, or the logic level of a controller GPIO."""
        members = self.members(net)
        for node in sorted(members):
            pin = self.pin(node)
            if pin and pin.kind == "power_out" and pin.voltage is not None:
                return pin.voltage
        if any(node in members for node in self.controller_signal_nodes()):
            return self.logic_voltage()
        return None


def _net(circuit, parts, ctx) -> Netlist:
    return Netlist(circuit, parts, ctx)


# ── rules ────────────────────────────────────────────────────────────────────
def supply_range(component: Component, pin: str) -> tuple[float | None, float | None, bool, tuple[str, ...]]:
    """(low, high, chip_only, missing field names) for a power_in pin.

    A pin named VIN (or VSYS) uses the board's VIN range first; a motor driver's motor-supply pin uses only the motor
    range; otherwise the part's supply range. When that is missing, the bare chip's range is used and `chip_only` is
    True (the caller reports in range as UNKNOWN and out of range as WARN)."""
    if component.category in MOTOR_DRIVERS and pin.upper() in MOTOR_SUPPLY_PINS:
        low, _ = spec_number(component, MOTOR_SUPPLY_MIN)
        high, _ = spec_number(component, MOTOR_SUPPLY_MAX)
        return low, high, False, () if low is not None and high is not None else \
            (MOTOR_SUPPLY_MIN if low is None else MOTOR_SUPPLY_MAX)
    lows, highs = (VIN_MIN + SUPPLY_MIN, VIN_MAX + SUPPLY_MAX) if pin.upper() in VIN_PINS else (SUPPLY_MIN, SUPPLY_MAX)
    low, _ = spec_number(component, lows)
    high, _ = spec_number(component, highs)
    if low is not None and high is not None:
        return low, high, False, ()
    chip_low, _ = spec_number(component, CHIP_SUPPLY_MIN)
    chip_high, _ = spec_number(component, CHIP_SUPPLY_MAX)
    if chip_low is not None and chip_high is not None:
        return chip_low, chip_high, True, ()
    return low, high, False, lows if low is None else highs


@rule("R01_supply_voltage")
def supply_voltage(circuit, parts, ctx):
    """Every connected power_in pin sits on a net whose voltage is inside the part's supply range."""
    nl, out = _net(circuit, parts, ctx), []
    for node in sorted(nl.parent):
        if nl.kind(node) != "power_in":
            continue
        ref, component = node[0], parts[node[0]]
        volts = nl.net_voltage(nl.net(node))
        low, high, chip_only, field_names = supply_range(component, node[1])
        chip = " (chip limit)" if chip_only else ""
        if volts is None:
            out.append(_result("R01_supply_voltage", "UNKNOWN", [ref], f"{ref}.{node[1]}: voltage of net {nl.name(nl.net(node))} is unknown"))
        elif low is None or high is None:
            out.append(_result("R01_supply_voltage", "UNKNOWN", [ref], missing(field_names, ref, component)))
        elif low - TOLERANCE_V <= volts <= high + TOLERANCE_V and chip_only and component.form_factor != "bare_ic":
            # the bare chip's range says nothing about the board around it (a breakout's regulator may need more)
            out.append(_result("R01_supply_voltage", "UNKNOWN", [ref],
                               f"{ref} gets {volts:g} V, inside its chip's {low:g}–{high:g} V, but the catalogue has no "
                               f"supply range for the {component.form_factor or 'module'} itself: "
                               f"{missing(SUPPLY_MIN + SUPPLY_MAX, ref, component)}",
                               fix=f"add supply_min / supply_max for {component.id} from the seller page"))
        elif low - TOLERANCE_V <= volts <= high + TOLERANCE_V:
            out.append(_result("R01_supply_voltage", "PASS", [ref], f"{ref} gets {volts:g} V (allowed {low:g}–{high:g} V{chip})"))
        elif chip_only:
            out.append(_result("R01_supply_voltage", "WARN", [ref],
                               f"{ref} gets {volts:g} V; its chip is rated {low:g}–{high:g} V and the catalogue has no "
                               "module supply range", fix=f"check that the {ref} module regulates {volts:g} V, or power "
                               f"it from a {low:g}–{high:g} V rail"))
        else:
            out.append(_result("R01_supply_voltage", "FAIL", [ref], f"{ref} gets {volts:g} V but needs {low:g}–{high:g} V",
                               fix=f"power {ref} from a {low:g}–{high:g} V rail"))
    return out or [_result("R01_supply_voltage", "PASS", [], "no powered parts to check")]


def _driven_voltage(nl: Netlist, node: Node) -> tuple[float | None, str | None]:
    """Output voltage a part pin drives, or (None, missing-spec message)."""
    ref, component, pin = node[0], nl.parts[node[0]], nl.pin(node)
    names = OUTPUT_HIGH[pin.kind]
    value, _ = spec_number(component, names)
    if value is None:
        value = pin.voltage
    return (value, None) if value is not None else (None, missing(names, ref, component))


@rule("R02_logic_level")
def logic_level(circuit, parts, ctx):
    """A signal into a controller pin never exceeds the controller's logic voltage."""
    nl, out = _net(circuit, parts, ctx), []
    logic = nl.logic_voltage()
    for cnode in nl.controller_signal_nodes():
        net = nl.net(cnode)
        sources = [n for n in nl.members(net) if n[0] != cnode[0] and nl.kind(n) in OUTPUT_HIGH]
        dividers = [n for n in nl.members(net) if n[1] == "MID" and nl.kind(n) == "terminal"]
        checks: list[tuple[list[str], float | None, str | None]] = []
        for src in sources:
            volts, why = _driven_voltage(nl, src)
            checks.append(([src[0]], volts, why))
        for mid in dividers:
            checks.append(_divider_output(nl, mid))
        for refs, volts, why in checks:
            refs = refs + [cnode[0]]
            label = f"{'/'.join(refs[:-1])} → {cnode[0]}.{cnode[1]}"
            if logic is None:
                out.append(_result("R02_logic_level", "UNKNOWN", refs, missing(("logic_voltage",), cnode[0], parts[cnode[0]])))
            elif volts is None:
                out.append(_result("R02_logic_level", "UNKNOWN", refs, f"{label}: {why}"))
            elif volts <= logic + TOLERANCE_V:
                out.append(_result("R02_logic_level", "PASS", refs, f"{label}: {volts:.2g} V ≤ {logic:g} V logic"))
            else:
                out.append(_result("R02_logic_level", "FAIL", refs, f"{label}: {volts:.2g} V exceeds {logic:g} V logic",
                                   fix="add a voltage divider or level shifter"))
    return out or [_result("R02_logic_level", "PASS", [], "no external signals drive controller pins")]


def _divider_output(nl: Netlist, mid: Node) -> tuple[list[str], float | None, str | None]:
    ref, component = mid[0], nl.parts[mid[0]]
    top_net = nl.net((ref, "TOP"))
    sources = [n for n in nl.members(top_net) if n[0] != ref and nl.kind(n) in OUTPUT_HIGH] if top_net else []
    if not sources:
        return [ref], None, f"nothing drives {ref}.TOP"
    v_in, why = _driven_voltage(nl, sources[0])
    r_top, _ = spec_number(component, DIVIDER_RATIO[0])
    r_bottom, _ = spec_number(component, DIVIDER_RATIO[1])
    if v_in is None:
        return [sources[0][0], ref], None, why
    if r_top is None or r_bottom is None:
        return [sources[0][0], ref], None, missing(DIVIDER_RATIO[0] if r_top is None else DIVIDER_RATIO[1], ref, component)
    return [sources[0][0], ref], v_in * r_bottom / (r_top + r_bottom), None


@rule("R03_gpio_current")
def gpio_current(circuit, parts, ctx):
    """A load wired straight to a controller GPIO must not exceed the GPIO current limit."""
    nl, out = _net(circuit, parts, ctx), []
    controller = nl.controller
    for cnode in nl.controller_signal_nodes():
        for node in sorted(nl.members(nl.net(cnode))):
            if node[0] == cnode[0]:
                continue
            ref, component = node[0], parts[node[0]]
            label = f"{ref} on {cnode[0]}.{cnode[1]}"
            if component.category in INDUCTIVE:
                out.append(_result("R03_gpio_current", "FAIL", [ref, cnode[0]],
                                   f"{label}: a {component.category} must never be driven directly by a GPIO",
                                   fix="add a MOSFET/transistor driver"))
            elif nl.kind(node) == "power_in":
                load = current_ma(component, LOAD_CURRENT)
                limit = current_ma(controller, GPIO_MAX_CURRENT)
                typical_only = limit is None and current_ma(controller, GPIO_TYPICAL_CURRENT) is not None
                if typical_only:
                    limit = GPIO_SAFE_MA
                if load is None:
                    out.append(_result("R03_gpio_current", "UNKNOWN", [ref], missing(LOAD_CURRENT, ref, component)))
                elif typical_only and load > limit:
                    out.append(_result("R03_gpio_current", "WARN", [ref, cnode[0]],
                                       f"{label}: {load:g} mA > {limit:g} mA (the catalogue has only a typical GPIO "
                                       "source current, no rated limit)", fix="add a MOSFET/transistor driver"))
                elif limit is None:
                    out.append(_result("R03_gpio_current", "UNKNOWN", [cnode[0]], missing(GPIO_MAX_CURRENT, cnode[0], controller)))
                elif load <= limit:
                    out.append(_result("R03_gpio_current", "PASS", [ref, cnode[0]], f"{label}: {load:g} mA ≤ {limit:g} mA"))
                else:
                    out.append(_result("R03_gpio_current", "FAIL", [ref, cnode[0]], f"{label}: {load:g} mA > {limit:g} mA GPIO limit",
                                       fix="add a MOSFET/transistor driver"))
    return out or [_result("R03_gpio_current", "PASS", [], "no loads are driven directly by a GPIO")]


def _loads_of(nl: Netlist, driver_ref: str) -> list[str]:
    """Non-passive parts sharing a net with the driver's switched pin (D / OUT-)."""
    loads = set()
    for pin in ("D", "OUT-"):
        net = nl.net((driver_ref, pin))
        for ref, _ in nl.members(net) if net else ():
            component = nl.parts.get(ref)
            if ref != driver_ref and component and component.category not in PASSIVE | {"power_supply", "battery"}:
                loads.add(ref)
    return sorted(loads)


@rule("R04_driver_rating")
def driver_rating(circuit, parts, ctx):
    """Driver current rating covers its load; its gate threshold works at the controller's logic voltage."""
    nl, out = _net(circuit, parts, ctx), []
    logic = nl.logic_voltage()
    for ref in sorted(r for r in nl.used_refs() if r in parts and parts[r].category in DRIVERS):
        driver = parts[ref]
        loads = _loads_of(nl, ref)
        rating = current_ma(driver, DRIVER_CURRENT)
        if not loads:
            out.append(_result("R04_driver_rating", "WARN", [ref], f"{ref} does not switch any load"))
        for load_ref in loads:
            load = current_ma(parts[load_ref], LOAD_CURRENT)
            if load is None:
                out.append(_result("R04_driver_rating", "UNKNOWN", [ref, load_ref], missing(LOAD_CURRENT, load_ref, parts[load_ref])))
            elif rating is None:
                out.append(_result("R04_driver_rating", "UNKNOWN", [ref, load_ref], missing(DRIVER_CURRENT, ref, driver)))
            elif load <= rating:
                out.append(_result("R04_driver_rating", "PASS", [ref, load_ref], f"{ref} rated {rating / 1000:g} A ≥ {load_ref} {load:g} mA"))
            else:
                out.append(_result("R04_driver_rating", "FAIL", [ref, load_ref], f"{load_ref} draws {load:g} mA, {ref} is rated {rating:g} mA",
                                   fix="use a driver with a higher current rating"))
        vth, _ = spec_number(driver, GATE_THRESHOLD)
        if vth is None:
            out.append(_result("R04_driver_rating", "UNKNOWN", [ref], missing(GATE_THRESHOLD, ref, driver)))
        elif logic is None:
            out.append(_result("R04_driver_rating", "UNKNOWN", [ref], "controller logic_voltage unknown"))
        elif vth > logic:
            out.append(_result("R04_driver_rating", "FAIL", [ref], f"{ref} V_GS(th) up to {vth:g} V > {logic:g} V logic: may not turn on",
                               fix="use a logic-level MOSFET (e.g. IRLZ44N)"))
        elif spec_flag(driver, "logic_level") is False:
            out.append(_result("R04_driver_rating", "WARN", [ref], f"{ref} V_GS(th) ≤ {vth:g} V but it is not a logic-level part: "
                               f"it will only partly turn on at {logic:g} V", fix="use a logic-level MOSFET (e.g. IRLZ44N)"))
        else:
            out.append(_result("R04_driver_rating", "PASS", [ref], f"{ref} V_GS(th) ≤ {vth:g} V works with {logic:g} V logic"))
    return out or [_result("R04_driver_rating", "PASS", [], "no drivers in this circuit")]


@rule("R05_flyback")
def flyback(circuit, parts, ctx):
    """Inductive loads need a reverse diode across them (cathode to +) or a driver with built-in flyback."""
    nl, out = _net(circuit, parts, ctx), []
    for ref in sorted(r for r in nl.used_refs() if r in parts and parts[r].category in INDUCTIVE):
        load = parts[ref]
        load_nodes = [(ref, p.name) for p in load.pins if nl.net((ref, p.name))]
        load_nets = {nl.net(n) for n in load_nodes}
        positive = next((nl.net(n) for n in load_nodes if nl.kind(n) == "power_in"), None)
        status, message, fix = "WARN", f"{ref} ({load.category}) has no flyback diode", "add a 1N4007 across the load, cathode (band) to +"
        for dref in sorted(r for r in nl.used_refs() if r in parts and parts[r].category == "diode"):
            cathode, anode = nl.net((dref, "Cathode")), nl.net((dref, "Anode"))
            if cathode and anode and {cathode, anode} == load_nets and len(load_nets) == 2:
                if positive is None:
                    status, message, fix = "UNKNOWN", f"{dref} is across {ref} but {ref} has no power_in pin to tell + from −", None
                elif cathode == positive:
                    status, message, fix = "PASS", f"{dref} is across {ref}, cathode to +", None
                else:
                    status, message, fix = "FAIL", f"{dref} is across {ref} the wrong way round: it shorts the supply when the driver turns on", "turn the diode round: band to +"
                break
        else:
            drivers = [r for r in nl.used_refs() if r in parts and parts[r].category in DRIVERS and ref in _loads_of(nl, r)]
            if any(spec_flag(parts[d], "has_flyback") for d in drivers):
                status, message, fix = "PASS", f"{ref} is switched by a driver with built-in flyback", None
        out.append(_result("R05_flyback", status, [ref], message, fix))
    return out or [_result("R05_flyback", "PASS", [], "no inductive loads")]


@rule("R06_common_ground")
def common_ground(circuit, parts, ctx):
    """Every ground pin of every part in the circuit is on one shared net."""
    nl = _net(circuit, parts, ctx)
    ground_nets: dict[Node, list[str]] = defaultdict(list)
    unconnected = []
    for ref in sorted(nl.used_refs()):
        for pin in parts[ref].pins if ref in parts else ():
            if pin.kind == "gnd":
                net = nl.net((ref, pin.name))
                if net is None:
                    unconnected.append(f"{ref}.{pin.name}")
                else:
                    ground_nets[net].append(f"{ref}.{pin.name}")
    refs = [p.split(".")[0] for p in unconnected] + [p.split(".")[0] for ps in ground_nets.values() for p in ps]
    if unconnected:
        return [_result("R06_common_ground", "FAIL", refs, f"ground pin(s) not connected: {', '.join(unconnected)}",
                        fix="connect every GND to the common ground")]
    if len(ground_nets) > 1:
        groups = "; ".join(f"{nl.name(net)}: {', '.join(pins)}" for net, pins in ground_nets.items())
        return [_result("R06_common_ground", "FAIL", refs, f"{len(ground_nets)} separate ground nets ({groups})",
                        fix="join all grounds into one net")]
    if not ground_nets:
        return [_result("R06_common_ground", "UNKNOWN", [], "no ground pins found in the catalogue for these parts")]
    return [_result("R06_common_ground", "PASS", refs, "all grounds share one net")]


@rule("R07_adc_pin")
def adc_pin(circuit, parts, ctx):
    """Analog sensor outputs land on an ADC-capable pin; with Wi-Fi on an ESP32, not on ADC2."""
    nl, out = _net(circuit, parts, ctx), []
    controller, wifi = nl.controller, bool(ctx.get("wifi"))
    caps = PinCapabilities(controller) if controller else None
    for node in sorted(nl.parent):
        if node[0] == nl.controller_ref or nl.kind(node) != "analog_out":
            continue
        targets = [n for n in nl.members(nl.net(node)) if n[0] == nl.controller_ref]
        for cnode in targets:
            label, refs = f"{node[0]}.{node[1]} → {cnode[0]}.{cnode[1]}", [node[0], cnode[0]]
            if cnode[1] not in caps.adc:
                out.append(_result("R07_adc_pin", "FAIL", refs, f"{label}: {cnode[1]} is not an ADC pin", fix="move it to an ADC pin"))
            elif wifi and cnode[1] in caps.adc2:
                out.append(_result("R07_adc_pin", "FAIL", refs, f"{label}: {cnode[1]} is ADC2, which does not work while Wi-Fi is on",
                                   fix="move it to an ADC1 pin (GPIO32–39)"))
            else:
                out.append(_result("R07_adc_pin", "PASS", refs, f"{label}: ADC-capable"))
        if not targets:
            out.append(_result("R07_adc_pin", "WARN", [node[0]], f"{node[0]}.{node[1]} is not wired to the controller"))
    return out or [_result("R07_adc_pin", "PASS", [], "no analog sensor outputs")]


@rule("R08_forbidden_pins")
def forbidden_pins(circuit, parts, ctx):
    """No connections to forbidden (flash) pins; strapping pins are a warning."""
    nl, out = _net(circuit, parts, ctx), []
    controller = nl.controller
    if controller is None:
        return [_result("R08_forbidden_pins", "UNKNOWN", [], "no controller in the circuit")]
    caps = PinCapabilities(controller)
    for ref, pin in sorted(n for n in nl.parent if n[0] == nl.controller_ref):
        if pin in caps.forbidden:
            out.append(_result("R08_forbidden_pins", "FAIL", [ref], f"{ref}.{pin} is reserved (internal flash) and must not be used",
                               fix="use another GPIO"))
        elif pin in caps.strapping:
            out.append(_result("R08_forbidden_pins", "WARN", [ref], f"{ref}.{pin} is a boot strapping pin: a part pulling it may stop the board booting",
                               fix="use a non-strapping GPIO if one is free"))
    return out or [_result("R08_forbidden_pins", "PASS", [nl.controller_ref], "no forbidden or strapping pins used")]


@rule("R09_power_budget")
def power_budget(circuit, parts, ctx):
    """Known load currents on each supply output stay within the supply's rating."""
    nl, out = _net(circuit, parts, ctx), []
    for node in sorted(nl.parent):
        if nl.kind(node) != "power_out":
            continue
        ref, supply = node[0], parts[node[0]]
        loads = sorted({n[0] for n in nl.members(nl.net(node)) if n[0] != ref and nl.kind(n) == "power_in"})
        if not loads:
            continue
        label, refs = f"{ref}.{node[1]} ({nl.name(nl.net(node))})", [ref, *loads]
        unknown = [missing(LOAD_CURRENT, r, parts[r]) for r in loads if current_ma(parts[r], LOAD_CURRENT) is None]
        capacity = current_ma(supply, SUPPLY_CAPACITY)
        if capacity is None:
            unknown.insert(0, missing(SUPPLY_CAPACITY, ref, supply))
        if unknown:
            out.append(_result("R09_power_budget", "UNKNOWN", refs, f"{label}: " + "; ".join(unknown)))
            continue
        total = sum(current_ma(parts[r], LOAD_CURRENT) for r in loads)
        status = "PASS" if total <= capacity else "FAIL"
        out.append(_result("R09_power_budget", status, refs, f"{label}: loads {total:g} mA vs {capacity:g} mA available",
                           fix=None if status == "PASS" else "use a bigger supply or power the load separately"))
    return out or [_result("R09_power_budget", "PASS", [], "no supply outputs feed loads")]


def _required_pins(component: Component) -> list[str] | None:
    spec = component.specs.get("required_pins")
    if spec is None or spec.value is None:
        return None
    value = spec.value
    return value if isinstance(value, list) else [p.strip() for p in str(value).split(",") if p.strip()]


@rule("R10_unconnected_pins")
def unconnected_pins(circuit, parts, ctx):
    """Every pin listed in a part's required_pins spec is connected."""
    nl, out, unknown = _net(circuit, parts, ctx), [], []
    for ref in sorted(r for r in nl.used_refs() if r in parts):
        required = _required_pins(parts[ref])
        if required is None:
            unknown.append(ref)
            continue
        loose = [p for p in required if nl.net((ref, p)) is None]
        if loose:
            out.append(_result("R10_unconnected_pins", "WARN", [ref], f"{ref}: required pin(s) not connected: {', '.join(loose)}",
                               fix="connect them as the datasheet describes"))
        else:
            out.append(_result("R10_unconnected_pins", "PASS", [ref], f"{ref}: all required pins connected"))
    if unknown:
        out.append(_result("R10_unconnected_pins", "UNKNOWN", unknown,
                           "missing spec: required_pins on " + ", ".join(f"{r} ({parts[r].id})" for r in unknown)))
    return out


def _i2c_address(component: Component) -> int | None:
    return int(component.i2c_address, 16) if component.i2c_address else None


@rule("R11_i2c_address_conflict")
def i2c_address_conflict(circuit, parts, ctx):
    """Devices sharing an I2C bus (their SDA pins on one net) must have different addresses."""
    nl, out = _net(circuit, parts, ctx), []
    buses: dict[Node, list[str]] = defaultdict(list)
    for ref in sorted(nl.used_refs()):
        component = parts.get(ref)
        if component is None or ref == nl.controller_ref:
            continue
        sda = next((p.name for p in component.pins if p.name.upper() == "SDA"), None)
        if sda and nl.net((ref, sda)):
            buses[nl.net((ref, sda))].append(ref)
    for net, refs in buses.items():
        bus = nl.name(net)
        if len(refs) == 1:
            out.append(_result("R11_i2c_address_conflict", "PASS", refs, f"{refs[0]} is the only device on I2C bus {bus}"))
            continue
        unknown = [r for r in refs if _i2c_address(parts[r]) is None]
        if unknown:
            out.append(_result("R11_i2c_address_conflict", "UNKNOWN", refs,
                               "; ".join(f"missing spec: i2c_address on {r} ({parts[r].id})" for r in unknown)))
            continue
        by_address: dict[int, list[str]] = defaultdict(list)
        for r in refs:
            by_address[_i2c_address(parts[r])].append(r)
        clashes = {a: rs for a, rs in by_address.items() if len(rs) > 1}
        for address, rs in sorted(clashes.items()):
            out.append(_result("R11_i2c_address_conflict", "FAIL", rs,
                               f"{' and '.join(rs)} both use address 0x{address:02x} on I2C bus {bus}",
                               fix="change one module's address (address pin or jumper) or put it on a second I2C bus"))
        if not clashes:
            out.append(_result("R11_i2c_address_conflict", "PASS", refs,
                               f"I2C bus {bus}: {len(refs)} devices with different addresses"))
    return out or [_result("R11_i2c_address_conflict", "PASS", [], "no I2C devices")]


def _signal_voltage(nl: Netlist, node: Node) -> tuple[float | None, str | None]:
    """A module's logic output level: its signal_voltage, else the output spec / pin voltage R02 uses."""
    component = nl.parts[node[0]]
    if component.signal_voltage is not None:
        return component.signal_voltage, None
    volts, _ = _driven_voltage(nl, node)
    if volts is not None:
        return volts, None
    return None, f"missing spec: signal_voltage on {node[0]} ({component.id})"


def _input_limit(nl: Netlist, node: Node) -> float | None:
    """Highest logic level a module's digital input accepts: the pin's rated voltage, else the part's
    logic_voltage spec. None when neither is in the catalogue (most inputs: not flagged)."""
    pin = nl.pin(node)
    if pin is not None and pin.voltage is not None:
        return pin.voltage
    value, _ = spec_number(nl.parts[node[0]], ("logic_voltage",))
    return value


@rule("R12_signal_level")
def signal_level(circuit, parts, ctx):
    """A module output wired straight to a controller input (no divider or level shifter between) is within logic
    level, and a controller output wired straight to a module input does not exceed that input's rated level
    (e.g. a 5 V Arduino TX into a 3.3 V HC-05 RXD)."""
    nl, out = _net(circuit, parts, ctx), []
    logic = nl.logic_voltage()
    for cnode in nl.controller_signal_nodes():
        for node in sorted(nl.members(nl.net(cnode))):
            ref = node[0]
            if ref == cnode[0] or ref not in parts or nl.kind(node) not in OUTPUT_HIGH \
                    or parts[ref].category in LEVEL_SHIFTERS:
                continue
            refs, label = [ref, cnode[0]], f"{ref}.{node[1]} → {cnode[0]}.{cnode[1]}"
            volts, why = _signal_voltage(nl, node)
            if logic is None:
                out.append(_result("R12_signal_level", "UNKNOWN", refs, missing(("logic_voltage",), cnode[0], parts[cnode[0]])))
            elif volts is None:
                out.append(_result("R12_signal_level", "UNKNOWN", refs, f"{label}: {why}"))
            elif volts <= logic + TOLERANCE_V:
                out.append(_result("R12_signal_level", "PASS", refs, f"{label}: {volts:g} V signal ≤ {logic:g} V logic"))
            else:
                out.append(_result("R12_signal_level", "FAIL", refs,
                                   f"{label}: {volts:g} V signal into {logic:g} V logic with no level shifter or divider",
                                   fix="add a level shifter or divider"))
        if logic is None:
            continue
        for node in sorted(nl.members(nl.net(cnode))):
            ref = node[0]
            if ref == cnode[0] or ref not in parts or nl.kind(node) != "digital_in" \
                    or parts[ref].category in LEVEL_SHIFTERS:
                continue
            limit = _input_limit(nl, node)
            if limit is None or logic <= limit + TOLERANCE_V:
                continue
            out.append(_result("R12_signal_level", "FAIL", [ref, cnode[0]],
                               f"{cnode[0]}.{cnode[1]} → {ref}.{node[1]}: {logic:g} V controller output into a "
                               f"{limit:g} V input with no divider or level shifter",
                               fix=f"put a 1k/2k divider (res_1k_2k) or a level shifter on the {ref}.{node[1]} line"))
    return out or [_result("R12_signal_level", "PASS", [], "no module outputs wired directly to controller inputs")]


@rule("R13_unresolved_connections")
def unresolved_connections(circuit, parts, ctx):
    """Every wire must come from catalogue pin/interface data; unresolved ones need a human."""
    out = [_result("R13_unresolved_connections", "WARN", [c.from_ref, c.to_ref],
                   f"{c.from_ref}.{c.from_pin} → {c.to_ref}.{c.to_pin} ({c.net}) could not be built from catalogue "
                   "data: design needs human review",
                   fix="check both datasheets and confirm this wire by hand")
           for c in circuit if c.unresolved]
    return out or [_result("R13_unresolved_connections", "PASS", [], "all connections come from catalogue data")]
