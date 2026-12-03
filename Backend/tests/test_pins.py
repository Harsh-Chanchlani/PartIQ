import pytest

from Backend.app.catalogue import load_catalogue
from Backend.app.pins import PinAssignmentError, PinCapabilities, assign_pins, logic_condition, rail_pin
from Backend.app.schemas import Component

CAT = load_catalogue()
ESP32 = CAT.get("esp32_devkit_v1")
UNO = CAT.get("arduino_uno_r3")


def _spec_list(component, field):
    return set(component.specs[field].value)


ADC2 = _spec_list(ESP32, "adc2_pins")
FORBIDDEN = _spec_list(ESP32, "forbidden_pins")
INPUT_ONLY = _spec_list(ESP32, "input_only_pins")
STRAPPING = _spec_list(ESP32, "strapping_pins")


def _many(kind, n):
    return [(f"NET{i}", kind) for i in range(n)]


# ── the three ESP32 safety rules ─────────────────────────────────────────────
def test_wifi_never_uses_adc2_for_analog():
    caps = PinCapabilities(ESP32)
    max_adc = len([p for p in caps.signal_pins if caps.can(p, "adc", wifi=True)])
    result = assign_pins(ESP32, _many("adc", max_adc), wifi=True)
    assert len(result) == max_adc == 6  # ADC1: GPIO32–36, 39
    assert not set(result.values()) & ADC2
    with pytest.raises(PinAssignmentError):
        assign_pins(ESP32, _many("adc", max_adc + 1), wifi=True)


def test_without_wifi_adc2_is_allowed():
    result = assign_pins(ESP32, _many("adc", 8), wifi=False)
    assert set(result.values()) & ADC2


def test_outputs_never_on_input_only_pins():
    caps = PinCapabilities(ESP32)
    n = len([p for p in caps.signal_pins if caps.can(p, "dout", wifi=True)])
    result = assign_pins(ESP32, _many("dout", n), wifi=True)
    assert not set(result.values()) & INPUT_ONLY
    with pytest.raises(PinAssignmentError):
        assign_pins(ESP32, _many("dout", n + 1), wifi=True)


@pytest.mark.parametrize("wifi", [True, False])
def test_forbidden_pins_never_used(wifi):
    caps = PinCapabilities(ESP32)
    for kind in ("adc", "din", "dout"):
        n = len([p for p in caps.signal_pins if caps.can(p, kind, wifi)])
        assert not set(assign_pins(ESP32, _many(kind, n), wifi).values()) & FORBIDDEN


def test_input_only_pins_allowed_for_inputs():
    result = assign_pins(ESP32, _many("adc", 6), wifi=True)
    assert set(result.values()) & INPUT_ONLY


# ── preferences ──────────────────────────────────────────────────────────────
def test_strapping_pins_only_when_nothing_else_free():
    caps = PinCapabilities(ESP32)
    free_non_strapping = [p for p in caps.signal_pins if caps.can(p, "dout", True) and p not in STRAPPING]
    first = assign_pins(ESP32, _many("dout", len(free_non_strapping)), wifi=True)
    assert not set(first.values()) & STRAPPING
    more = assign_pins(ESP32, _many("dout", len(free_non_strapping) + 1), wifi=True)
    assert len(set(more.values()) & STRAPPING) == 1


def test_lowest_numbered_and_deterministic():
    needs = [("PUMP", "dout"), ("MOISTURE", "adc"), ("BUTTON", "din")]
    a = assign_pins(ESP32, needs, wifi=True)
    assert a == assign_pins(ESP32, needs, wifi=True)
    assert a["MOISTURE"] == "GPIO32"  # lowest ADC1 pin
    assert a["BUTTON"] == "GPIO4" and a["PUMP"] == "GPIO13"


def test_adc_assigned_before_digital_regardless_of_order():
    # a digital output listed first must not take an ADC pin an analog need could use
    uno_needs = [("LED", "dout"), ("SENSE", "adc")]
    result = assign_pins(UNO, uno_needs, wifi=False)
    assert result["SENSE"] == "A0" and result["LED"].startswith("D")


def test_uno_skips_serial_pins_and_prefers_digital_pins():
    result = assign_pins(UNO, [("ECHO", "din"), ("TRIG", "dout"), ("LED", "dout")], wifi=False)
    assert result == {"ECHO": "D2", "TRIG": "D3", "LED": "D4"}  # D0/D1 forbidden; A1 not used before D-pins
    assert not set(result.values()) & set(UNO.specs["forbidden_pins"].value)


def test_esp32_digital_needs_take_lowest_gpio():
    # GPIO4 is ADC2 but still the lowest valid non-strapping digital pin
    assert assign_pins(ESP32, [("X", "dout")], wifi=True) == {"X": "GPIO4"}


def test_same_net_assigned_once():
    assert assign_pins(ESP32, [("X", "dout"), ("X", "dout")], wifi=False) == {"X": "GPIO4"}


def test_unknown_need_kind_raises():
    with pytest.raises(PinAssignmentError):
        assign_pins(ESP32, [("X", "pwm")], wifi=False)


def test_controller_without_pins_raises():
    bare = Component(id="bare", name="bare", category="microcontroller")
    with pytest.raises(PinAssignmentError, match="No free adc pin"):
        assign_pins(bare, [("X", "adc")], wifi=False)


# ── rails and logic level ────────────────────────────────────────────────────
def test_rail_pins_from_catalogue():
    assert rail_pin(UNO, "@GND") == "GND"
    assert rail_pin(UNO, "@5V") == "+5V"  # not IOREF, which is also a 5 V power_out
    assert rail_pin(UNO, "@VLOGIC") == "+5V"
    assert rail_pin(ESP32, "@GND") == "GND"
    assert rail_pin(ESP32, "@VLOGIC") == "3V3"
    assert rail_pin(ESP32, "@5V") == "VIN"  # only 5 V power_out on the DevKit
    with pytest.raises(ValueError):
        rail_pin(UNO, "@12V")


def test_missing_rails_return_none_not_a_guess():
    bare = Component(id="bare", name="bare", category="microcontroller",
                     pins=[{"name": "P1", "kind": "gpio"}],
                     specs={"logic_voltage": {"value": 3.3, "source_field": "t"}})
    assert rail_pin(bare, "@GND") is None and rail_pin(bare, "@VLOGIC") is None and rail_pin(bare, "@5V") is None
    unknown_logic = Component(id="u", name="u", category="microcontroller",
                              pins=[{"name": "3V3", "kind": "power_out", "voltage": 3.3}])
    assert rail_pin(unknown_logic, "@VLOGIC") is None


def test_logic_condition():
    assert logic_condition(ESP32) == "logic_3v3"
    assert logic_condition(UNO) == "logic_5v"
    assert logic_condition(Component(id="x", name="x", category="microcontroller")) is None
