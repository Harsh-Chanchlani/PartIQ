"""Interface recipes, the new pin needs (pwm, I2C) and unresolved circuit building."""

from pathlib import Path

import pytest
import yaml

from Backend.app.catalogue import load_catalogue
from Backend.app.circuit import CircuitError, build_circuit
from Backend.app.design.recipes import RecipeError, expand, has_recipe, load_recipe
from Backend.app.pins import PinAssignmentError, assign_pins, assign_pins_detailed
from Backend.app.projects import CircuitTemplate, RoleSpec
from Backend.app.schemas import SelectedPart, Spec

RECIPES = Path(__file__).resolve().parents[1] / "data" / "recipes"
INTERFACES = ["analog_sensor", "digital_sensor", "digital_output", "led", "i2c_module", "onewire",
              "ultrasonic", "servo", "switched_load"]
CAT = load_catalogue()
ESP32, UNO = CAT.get("esp32_devkit_v1"), CAT.get("arduino_uno_r3")


def with_specs(component, **specs):
    extra = {k: Spec(value=v, source_field="test") for k, v in specs.items()}
    return component.model_copy(update={"specs": {**component.specs, **extra}})


# ── recipes ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("interface", INTERFACES)
def test_every_required_recipe_loads(interface):
    recipe = load_recipe(interface)
    assert recipe.interface == interface and recipe.controller_pins and recipe.connections
    assert has_recipe(interface)


def test_recipe_extra_parts_match_the_prompt():
    assert load_recipe("led").parts["resistor"].component == "res_220"
    assert load_recipe("onewire").parts["pullup"].component == "res_4k7"
    sw = load_recipe("switched_load").parts
    assert sw["driver"].category == "mosfet" and sw["driver"].require == {"logic_level": True}
    assert (sw["gate_resistor"].component, sw["gate_pulldown"].component) == ("res_220", "res_10k")
    assert sw["flyback"].component == "diode_1n4007" and sw["flyback"].include_if == "inductive"
    assert sw["power"].category == "power_supply" and sw["power"].shared
    assert load_recipe("i2c_module").controller_pins == ["i2c_bus"]
    assert load_recipe("servo").controller_pins == ["pwm"]


def test_no_recipe_for_controller_or_unknown():
    assert not has_recipe("controller") and not has_recipe(None)
    with pytest.raises(RecipeError, match="No wiring recipe"):
        load_recipe("spi_module")


@pytest.mark.parametrize("change, message", [
    ({"controller_pins": ["gpio_in"]}, "do not match"),                              # tokens say @ADC
    ({"connections": [["ghost.VCC", "controller.@GND", "GND"]]}, "unknown part"),
    ({"connections": [["self.@ADC", "controller.GND", "GND"]]}, "only allowed on the controller"),
    ({"parts": {"r": {"component": "res_220", "category": "resistor", "ref_prefix": "R"}}}, "exactly one"),
    ({"parts": {"self": {"component": "res_220", "ref_prefix": "R"}}}, "reserved"),
])
def test_invalid_recipes_rejected(tmp_path, change, message):
    data = yaml.safe_load((RECIPES / "analog_sensor.yaml").read_text(encoding="utf-8"))
    (tmp_path / "analog_sensor.yaml").write_text(yaml.safe_dump({**data, **change}), encoding="utf-8")
    with pytest.raises(RecipeError, match=message):
        load_recipe("analog_sensor", tmp_path)


def test_expand_substitutes_and_drops_inactive_parts():
    recipe = load_recipe("analog_sensor")
    conns = expand(recipe, "soil", "5v", {"self": "soil"})
    assert [(str(c.a), str(c.b), c.net) for c in conns] == [
        ("soil.VCC", "controller.@5V", "VCC_5V"), ("soil.GND", "controller.@GND", "GND"),
        ("soil.AOUT|AO|OUT", "controller.@ADC", "SOIL")]  # the pin choice is made when the circuit is built
    led = expand(load_recipe("led"), "lamp", "vlogic", {"self": "lamp"})  # resistor not in names → its lines dropped
    assert [str(c.a) for c in led] == ["lamp.C"]
    ultrasonic = expand(load_recipe("ultrasonic"), "tank", "vlogic", {"self": "tank", "echo_divider": "tank_div"})
    assert {c.when for c in ultrasonic} == {None, "logic_5v", "logic_3v3"}


# ── pins: pwm and I2C ────────────────────────────────────────────────────────
def test_i2c_uses_the_controller_spec_and_is_reserved_first():
    esp = with_specs(ESP32, i2c_sda_pin="GPIO21", i2c_scl_pin="GPIO22")
    needs = [("A", "dout")] * 1 + [("SDA", "i2c_sda"), ("SCL", "i2c_scl")]
    assigned, unresolved = assign_pins_detailed(esp, needs, wifi=False)
    assert assigned["SDA"] == "GPIO21" and assigned["SCL"] == "GPIO22" and unresolved == {}
    assert assigned["A"] not in ("GPIO21", "GPIO22")


def test_i2c_without_spec_is_unresolved_never_guessed():
    esp = ESP32.model_copy(update={"specs": {k: v for k, v in ESP32.specs.items() if not k.startswith("i2c_")}})
    assigned, unresolved = assign_pins_detailed(esp, [("SDA", "i2c_sda"), ("SCL", "i2c_scl")], wifi=False)
    assert assigned == {}
    assert unresolved == {"SDA": "missing spec: i2c_sda_pin on esp32_devkit_v1",
                          "SCL": "missing spec: i2c_scl_pin on esp32_devkit_v1"}
    with pytest.raises(PinAssignmentError, match="i2c_sda_pin"):
        assign_pins(esp, [("SDA", "i2c_sda")], wifi=False)


def test_i2c_spec_naming_a_forbidden_pin_is_unresolved():
    esp = with_specs(ESP32, i2c_sda_pin="GPIO6", i2c_scl_pin="GPIO22")  # GPIO6 is flash
    _, unresolved = assign_pins_detailed(esp, [("SDA", "i2c_sda")], wifi=False)
    assert "SDA" in unresolved


def test_pwm_needs_catalogue_data():
    _, unresolved = assign_pins_detailed(ESP32, [("SERVO", "pwm")], wifi=False)
    assert "no PWM-capable pins" in unresolved["SERVO"]
    esp = with_specs(ESP32, pwm_pins=["GPIO13", "GPIO4"])
    assigned, unresolved = assign_pins_detailed(esp, [("SERVO", "pwm"), ("LED", "dout")], wifi=False)
    assert assigned == {"SERVO": "GPIO4", "LED": "GPIO13"} and unresolved == {}


def test_old_need_order_unchanged():
    """adc → din → dout still assigned in that order (Mode A pin maps must not move)."""
    needs = [("OUT", "dout"), ("IN", "din"), ("AN", "adc")]
    assert assign_pins(UNO, needs, wifi=False) == {"AN": "A0", "IN": "D2", "OUT": "D3"}


def test_running_out_of_adc_pins_is_a_clear_error():
    needs = [(f"S{i}", "adc") for i in range(7)]
    with pytest.raises(PinAssignmentError, match="No free adc pin for net S6"):
        assign_pins(ESP32, needs, wifi=True)  # only 6 ADC1 pins with Wi-Fi on


# ── circuit: unresolved mode ─────────────────────────────────────────────────
def _template(connections, **roles):
    return CircuitTemplate(name="t", roles={"controller": RoleSpec(category="microcontroller", ref="U1"), **roles},
                           connections=connections)


def _parts(**refs):
    return [SelectedPart(role=role, component_id=cid, ref=ref, reason="r") for role, (cid, ref) in refs.items()]


def test_unknown_pin_and_missing_role_become_unresolved():
    template = _template(
        [["soil.AOUT", "controller.@ADC", "SOIL"], ["soil.NOPE", "controller.@GND", "GND"],
         ["ghost.VCC", "controller.@VLOGIC", "VCC_LOGIC"]],
        soil=RoleSpec(category="soil_sensor", ref="S1"), ghost=RoleSpec(category="unknown", ref="X1"),
    )
    parts = _parts(controller=("esp32_devkit_v1", "U1"), soil=("soil_cap_v12", "S1"))
    wires = build_circuit(template, parts, {"SOIL": "GPIO32"}, CAT, allow_unresolved=True)
    assert [(w.from_ref, w.from_pin, w.to_pin, w.unresolved) for w in wires] == [
        ("S1", "AOUT", "GPIO32", False), ("S1", "NOPE", "GND", True), ("X1", "VCC", "@VLOGIC", True)]
    assert "no pin 'NOPE'" in wires[1].reason and "no Tier A part selected for role ghost" in wires[2].reason
    with pytest.raises(CircuitError):  # template mode never tolerates a missing required role
        build_circuit(template, parts, {"SOIL": "GPIO32"}, CAT)


def test_unassigned_net_uses_the_pin_reason():
    template = _template([["m.SDA", "controller.@SDA", "SDA"]], m=RoleSpec(category="x", ref="M1"))
    parts = _parts(controller=("esp32_devkit_v1", "U1"), m=("hc_sr04", "M1"))
    [wire] = build_circuit(template, parts, {}, CAT, allow_unresolved=True,
                           unresolved_nets={"SDA": "missing spec: i2c_sda_pin on esp32_devkit_v1"})
    assert wire.unresolved and wire.to_pin == "@SDA" and "i2c_sda_pin" in wire.reason
