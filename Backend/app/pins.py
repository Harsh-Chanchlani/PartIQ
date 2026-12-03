"""
Controller pin assignment: deterministic, catalogue-driven, no LLM.

Signal needs are (net, kind) with kind "adc" (analog in), "din" (digital in) or
"dout" (digital out). Capabilities come from the controller's catalogue entry:
pin kinds plus the specs forbidden_pins, strapping_pins, input_only_pins and
adc_pins / adc1_pins / adc2_pins.

Rules: forbidden and reserved pins are never used; strapping pins only when
nothing else is free; ADC2 pins are never used for analog input when Wi-Fi is
on (ESP32 ADC2 is unavailable while Wi-Fi runs); input-only pins are never
outputs. Among equals the lowest-numbered pin wins.
"""

import re
from typing import Literal

from Backend.app.schemas import Component

NeedKind = Literal["adc", "din", "dout"]
NEED_ORDER = {"adc": 0, "din": 1, "dout": 2}  # most constrained first
SIGNAL_NEED_TOKENS = {"@ADC": "adc", "@DIN": "din", "@DOUT": "dout"}  # template token → need kind

DIGITAL_KINDS = {"gpio", "digital_in", "digital_out", "pwm"}
INPUT_KINDS = DIGITAL_KINDS | {"adc"}
OUTPUT_KINDS = {"gpio", "digital_out", "pwm", "adc"}  # Uno A0–A5 can drive outputs
ADC_SPEC_FIELDS = ("adc_pins", "adc1_pins", "adc2_pins")


class PinAssignmentError(ValueError):
    """No valid free pin for a requested signal."""


def _spec_list(controller: Component, field: str) -> set[str]:
    spec = controller.specs.get(field)
    return set(spec.value) if spec and isinstance(spec.value, list) else set()


def _number(name: str) -> int:
    match = re.search(r"(\d+)$", name)
    return int(match.group(1)) if match else 10**6


class PinCapabilities:
    """What each controller pin may be used for, read from the catalogue."""

    def __init__(self, controller: Component):
        self.controller = controller
        self.kinds = {p.name: p.kind for p in controller.pins}
        self.forbidden = _spec_list(controller, "forbidden_pins") | {
            p.name for p in controller.pins if p.kind == "reserved"
        }
        self.strapping = _spec_list(controller, "strapping_pins")
        self.input_only = _spec_list(controller, "input_only_pins")
        self.adc2 = _spec_list(controller, "adc2_pins")
        self.adc = set().union(*(_spec_list(controller, f) for f in ADC_SPEC_FIELDS)) | {
            name for name, kind in self.kinds.items() if kind == "adc"
        }
        # signal pins: listed with a signal kind, or named in an ADC spec list (ESP32 ADC pins are GPIOs)
        listed = {name for name, kind in self.kinds.items() if kind in INPUT_KINDS}
        self.signal_pins = (listed | self.adc) - self.forbidden

    def kind(self, name: str) -> str:
        return self.kinds.get(name, "gpio")

    def can(self, name: str, need: NeedKind, wifi: bool) -> bool:
        if name not in self.signal_pins:
            return False
        if need == "adc":
            return name in self.adc and not (wifi and name in self.adc2)
        if need == "din":
            return self.kind(name) in INPUT_KINDS
        return self.kind(name) in OUTPUT_KINDS and name not in self.input_only

    def preference(self, name: str, need: NeedKind) -> tuple:
        """Sort key: non-strapping first; for digital needs, dedicated analog pins (kind "adc",
        e.g. Uno A0–A5) after digital ones; then the lowest number."""
        analog_only_kind = need != "adc" and self.kind(name) == "adc"
        return (name in self.strapping, analog_only_kind, _number(name), name)


def assign_pins(controller: Component, needs: list[tuple[str, NeedKind]], wifi: bool) -> dict[str, str]:
    """Map each net to a controller pin name; raise PinAssignmentError if impossible."""
    bad = [(net, kind) for net, kind in needs if kind not in NEED_ORDER]
    if bad:
        raise PinAssignmentError(f"unknown pin need(s) {bad}; expected one of {sorted(NEED_ORDER)}")
    caps = PinCapabilities(controller)
    order = sorted(enumerate(needs), key=lambda item: (NEED_ORDER[item[1][1]], item[0]))
    assigned: dict[str, str] = {}
    for _, (net, kind) in order:
        if net in assigned:
            continue
        used = set(assigned.values())
        candidates = [p for p in caps.signal_pins if p not in used and caps.can(p, kind, wifi)]
        if not candidates:
            raise PinAssignmentError(
                f"No free {kind} pin for net {net} on {controller.id} (wifi={wifi}); "
                f"already used: {sorted(used) or 'none'}"
            )
        assigned[net] = min(candidates, key=lambda p: caps.preference(p, kind))
    return assigned


def rail_pin(controller: Component, token: str) -> str | None:
    """Pin for a rail token (@GND, @VLOGIC, @5V), or None if the catalogue has no such pin."""
    if token == "@GND":
        return next((p.name for p in controller.pins if p.kind == "gnd"), None)
    if token == "@5V":
        volts = 5.0
    elif token == "@VLOGIC":
        spec = controller.specs.get("logic_voltage")
        if spec is None or not isinstance(spec.value, (int, float)) or isinstance(spec.value, bool):
            return None
        volts = float(spec.value)
    else:
        raise ValueError(f"unknown rail token {token!r}")
    matches = [p.name for p in controller.pins if p.kind == "power_out" and p.voltage == volts]
    # prefer the pin named for its voltage ("+5V", "3V3") over e.g. Uno IOREF, which is also 5 V
    label = "3V3" if volts == 3.3 else f"{volts:g}V"
    return next((name for name in matches if label in name.upper()), matches[0] if matches else None)


def logic_condition(controller: Component) -> str | None:
    """'logic_3v3' / 'logic_5v' from the logic_voltage spec, None if unknown."""
    spec = controller.specs.get("logic_voltage")
    value = spec.value if spec else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return {3.3: "logic_3v3", 5.0: "logic_5v"}.get(round(float(value), 1))
