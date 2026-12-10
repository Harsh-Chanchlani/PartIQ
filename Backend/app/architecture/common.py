"""
Shared helpers for the architecture views: part roles, net classes, signal types, voltage domains.

Everything here reads the circuit (connections), the catalogue entries of the selected parts and the rule
helpers in `Backend/app/rules.py` (Netlist, spec lookups). Nothing is estimated: a value the catalogue does not
have stays None and the views say which field is missing.
"""

import re
from dataclasses import dataclass, field

from Backend.app.catalogue import Catalogue
from Backend.app.pins import PinCapabilities
from Backend.app.projects import CONTROLLER_ROLE
from Backend.app.rules import Netlist, spec_number
from Backend.app.schemas import CheckResult, Component, Connection, SelectedPart

# ── part roles in the block diagram (by catalogue category) ──────────────────
SUPPLIES = {"power_supply", "battery", "battery_holder", "solar_panel"}
CONVERTERS = {"regulator", "buck_converter", "charger"}  # take power in, give a rail out
DRIVERS = {"transistor", "mosfet", "mosfet_module", "relay_module", "motor_driver", "level_shifter"}
PASSIVES = {"resistor", "capacitor", "diode"}  # drawn as badges on the edge they belong to
BUILD_MATERIALS = {"breadboard", "jumper_set"}  # omitted from the drawing, listed in a note
INPUT_INTERFACES = {"analog_sensor", "digital_sensor", "ultrasonic", "onewire"}
INPUT_CATEGORY_WORDS = ("sensor", "switch", "button")
VIN_PINS = {"VIN"}  # a dev board's VIN feeds its onboard regulator, whatever kind the catalogue gives it

Column = str  # "power" | "input" | "controller" | "driver" | "output" | "passive" | "build"


def column_of(component: Component | None, role: str | None = None) -> Column:
    """Where a part goes in the block diagram, from its catalogue category and interface."""
    if component is None:
        return "output"
    category = component.category
    if role == CONTROLLER_ROLE or category == "microcontroller":
        return "controller"
    if category in SUPPLIES or category in CONVERTERS:
        return "power"
    if category in DRIVERS:
        return "driver"
    if category in PASSIVES:
        return "passive"
    if category in BUILD_MATERIALS:
        return "build"
    if component.interface in INPUT_INTERFACES or any(w in category for w in INPUT_CATEGORY_WORDS):
        return "input"
    if component.interface == "i2c_module" and category != "display":
        return "input"  # I2C sensors (BME280, BH1750, VL53L0X); displays are outputs
    return "output"


def natural_key(text: str) -> tuple:
    """'R10' after 'R2': split digit runs so refs sort the way people read them."""
    return tuple(int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text or ""))


# ── the project as the views see it ─────────────────────────────────────────
@dataclass
class Project:
    """Selected parts by ref, their catalogue entries, the circuit as a Netlist and the checks."""

    parts: list[SelectedPart]
    circuit: list[Connection]
    checks: list[CheckResult]
    catalogue: Catalogue
    wifi: bool = False
    components: dict[str, Component] = field(default_factory=dict)  # ref → catalogue entry
    missing: dict[str, str] = field(default_factory=dict)  # ref → component id the catalogue does not have

    def __post_init__(self):
        for p in self.parts:
            if not p.ref:
                continue
            try:
                self.components[p.ref] = self.catalogue.get(p.component_id)
            except Exception:  # an id the catalogue no longer has: shown, never guessed
                self.missing[p.ref] = p.component_id
        ctx = {"wifi": self.wifi}
        if self.controller_ref:
            ctx["controller_ref"] = self.controller_ref
        self.netlist = Netlist(self.circuit, self.components, ctx)

    @property
    def part_by_ref(self) -> dict[str, SelectedPart]:
        return {p.ref: p for p in self.parts if p.ref}

    @property
    def controller_ref(self) -> str | None:
        by_role = next((p.ref for p in self.parts if p.role == CONTROLLER_ROLE and p.ref), None)
        if by_role:
            return by_role
        return next((ref for ref in sorted(self.components, key=natural_key)
                     if self.components[ref].category == "microcontroller"), None)

    @property
    def controller(self) -> Component | None:
        ref = self.controller_ref
        return self.components.get(ref) if ref else None

    @property
    def controller_signal_nodes(self) -> set:
        if not hasattr(self, "_signal_nodes"):
            self._signal_nodes = set(self.netlist.controller_signal_nodes())
        return self._signal_nodes

    def column(self, ref: str) -> Column:
        part = self.part_by_ref.get(ref)
        return column_of(self.components.get(ref), part.role if part else None)

    def name(self, ref: str) -> str:
        component = self.components.get(ref)
        return component.name if component else self.missing.get(ref, ref)

    def checks_for(self, ref: str, statuses=("FAIL", "WARN")) -> list[dict]:
        """Check results that name `ref`, worst first (FAIL before WARN), then by rule id."""
        order = {"FAIL": 0, "WARN": 1, "UNKNOWN": 2, "PASS": 3}
        hits = [c for c in self.checks if ref in c.components and c.status in statuses]
        hits.sort(key=lambda c: (order[c.status], c.rule_id))
        out: dict[tuple, dict] = {}
        for c in hits:  # one badge per rule and status; their messages joined
            entry = out.setdefault((c.rule_id, c.status), {"rule_id": c.rule_id, "status": c.status, "messages": []})
            if c.message not in entry["messages"]:
                entry["messages"].append(c.message)
        return [{"rule_id": e["rule_id"], "status": e["status"], "message": "; ".join(e["messages"])}
                for e in out.values()]


# ── nets ─────────────────────────────────────────────────────────────────────
def pin_kind(project: Project, ref: str, pin: str) -> str | None:
    return project.netlist.kind((ref, pin))


def net_class(project: Project, net) -> str:
    """'signal' (a controller GPIO on it, even when it powers a part such as an active buzzer), 'power' (a supply
    pin on it), 'ground' (ground pins and terminals only), else 'signal'."""
    members = project.netlist.members(net)
    if members & project.controller_signal_nodes:
        return "signal"
    kinds = {pin_kind(project, *node) for node in members}
    if kinds & {"power_out", "power_in"}:
        return "power"
    if "gnd" in kinds:
        return "ground"
    return "signal"


def is_power_input(project: Project, ref: str, pin: str) -> bool:
    """A pin that takes power in: kind power_in, or a board's VIN when another part's supply output is wired to it
    (VIN then feeds the onboard regulator, even where the catalogue lists it as an output, e.g. ESP32 DevKit VIN)."""
    kind = pin_kind(project, ref, pin)
    if kind == "power_in":
        return True
    if pin.upper() in VIN_PINS and project.column(ref) in ("controller", "power"):
        net = project.netlist.net((ref, pin))
        return any(other[0] != ref and pin_kind(project, *other) == "power_out"
                   and project.column(other[0]) == "power" for other in project.netlist.members(net))
    return False


def is_power_output(project: Project, ref: str, pin: str) -> bool:
    return pin_kind(project, ref, pin) == "power_out" and not is_power_input(project, ref, pin)


# ── signal types ─────────────────────────────────────────────────────────────
SIGNAL_TYPES = ("digital", "analog", "PWM", "I2C", "1-Wire", "UART", "power", "ground", "switched", "direct",
                "unresolved")
UART_PINS = {"RX", "TX", "RXD", "TXD"}
I2C_PINS = {"SDA", "SCL"}


def _kind(component: Component | None, pin: str | None) -> str | None:
    if component is None or not pin:
        return None
    try:
        return component.pin(pin).kind
    except KeyError:
        return None


def i2c_pins(controller: Component | None) -> set[str]:
    if controller is None:
        return set()
    pins = set()
    for name in ("i2c_sda_pin", "i2c_scl_pin"):
        spec = controller.specs.get(name)
        if spec and isinstance(spec.value, str):
            pins.add(spec.value)
    return pins


def signal_type(project: Project, controller_pin: str | None, peer: Component | None, peer_pin: str | None,
                net_label: str) -> str:
    """Signal type of a wire between the controller (pin `controller_pin`) and a part pin, from catalogue data:
    the part's interface and pin kind, the controller's I2C pin specs and PWM pin list, and the net name."""
    controller = project.controller
    peer_pin_u = (peer_pin or "").upper()
    ckind = _kind(controller, controller_pin)
    if ckind == "gnd":
        return "ground"
    if ckind in ("power_in", "power_out"):
        return "power"
    kind = _kind(peer, peer_pin)
    if kind == "gnd" and controller_pin is None:
        return "ground"
    if kind in ("power_in", "power_out") and controller_pin is None:
        return "power"
    if (peer is not None and peer.interface == "i2c_module" and peer_pin_u in I2C_PINS) or \
            (controller_pin and controller_pin in i2c_pins(controller) and net_label.upper() in I2C_PINS):
        return "I2C"
    if peer is not None and peer.interface == "onewire":
        return "1-Wire"
    if (peer is not None and peer.interface == "uart_module") or peer_pin_u in UART_PINS:
        return "UART"
    pwm_capable = controller_pin is not None and controller is not None and controller_pin in PinCapabilities(controller).pwm
    if (peer is not None and peer.interface == "servo") or ("PWM" in net_label.upper() and pwm_capable):
        return "PWM"
    if kind == "analog_out":
        return "analog"
    return "digital"


# ── voltages ─────────────────────────────────────────────────────────────────
SUPPLY_V_MAX = ("voltage_max", "output_voltage_max", "vout_max")
SUPPLY_V_NOMINAL = ("nominal_voltage", "output_voltage", "voltage_nominal", "voltage")


def spec_source(component: Component, names: tuple[str, ...]) -> dict | None:
    """{field, value, unit, source_file, source_page, verified} of the first spec present among `names`."""
    for name in names:
        spec = component.specs.get(name)
        if spec is not None and spec.value is not None:
            return {"field": name, "value": spec.value, "unit": spec.unit, "source_file": spec.source_file,
                    "source_page": spec.source_page, "verified": spec.verified}
    return None


def supply_voltage(component: Component, pin: str | None = None) -> tuple[float | None, float | None, str | None]:
    """(nominal, max, missing field) of a supply's output: the pin's catalogue voltage, else the voltage specs."""
    pin_v = None
    if pin:
        try:
            pin_v = component.pin(pin).voltage
        except KeyError:
            pin_v = None
    nominal = pin_v if pin_v is not None else spec_number(component, SUPPLY_V_NOMINAL)[0]
    high = spec_number(component, SUPPLY_V_MAX)[0]
    if high is None:
        high = pin_v
    missing = None if high is not None else SUPPLY_V_MAX[0]
    return nominal, high, missing


def volts_label(volts: float | None) -> str:
    return f"{volts:g} V" if volts is not None else "V unknown"
