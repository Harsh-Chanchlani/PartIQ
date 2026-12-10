"""Dec 2026 catalogue batch: 16 new parts (Tier B), the new vocabulary, the Mega / Pico controllers,
the clocked_serial / motor_driver / uart_module recipes and the rule behaviour the batch relies on."""

from pathlib import Path

import pytest

from Backend.app.catalogue import load_catalogue
from Backend.app.circuit import build_circuit, choose_pin, pin_needs
from Backend.app.design.recipes import RecipeError, expand, load_recipe
from Backend.app.pins import PinCapabilities, assign_pins_detailed, logic_condition, rail_pin
from Backend.app.projects import CircuitTemplate, RoleSpec
from Backend.app.rules import run_checks
from Backend.app.schemas import Connection, SelectedPart, Spec
from Backend.scripts.sheet_to_catalogue import build_catalogue, read_xlsx_sheets

BACKEND = Path(__file__).resolve().parents[1]
CAT = load_catalogue()
NEW_PARTS = {
    "arduino_mega_2560", "rpi_pico", "hc05_bluetooth", "hm10_ble", "neo6m_gps", "dht11", "mq2_module", "mq135_module",
    "acs712_module", "ina219_module", "hx711_module", "mpu6050_module", "max30102_module", "tm1637_display",
    "l298n_module", "tb6612fng_module",
}
UNO, ESP32, MEGA, PICO = (CAT.get(i) for i in ("arduino_uno_r3", "esp32_devkit_v1", "arduino_mega_2560", "rpi_pico"))


def with_specs(component, **specs):
    extra = {k: Spec(value=v, source_field="test") for k, v in specs.items()}
    return component.model_copy(update={"specs": {**component.specs, **extra}})


def w(a: str, b: str, net: str) -> Connection:
    (fr, fp), (tr, tp) = a.split(".", 1), b.split(".", 1)
    return Connection(from_ref=fr, from_pin=fp, to_ref=tr, to_pin=tp, net=net)


def results(circuit, parts, rule_id, wifi=False):
    return [r for r in run_checks(circuit, parts, {"wifi": wifi}) if r.rule_id == rule_id]


def wire_with_recipe(part_id: str, controller, rail: str = "vlogic", extras: dict[str, str] | None = None):
    """Wire one part to `controller` the way Mode B does: expand its recipe, assign pins, build the circuit.
    `extras` maps recipe part names to catalogue ids. Returns (connections, ref → component)."""
    part = CAT.get(part_id)
    recipe = load_recipe(part.interface)
    extras = extras or {}
    condition = logic_condition(controller)
    active = {local for local, p in recipe.parts.items() if local in extras and (p.when is None or p.when == condition)}
    names = {"self": "m", **{local: f"m_{local}" for local in active}}
    roles = {"controller": RoleSpec(category="microcontroller", ref="U1"), "m": RoleSpec(category=part.category, ref="M1")}
    parts = [SelectedPart(role="controller", component_id=controller.id, ref="U1", reason="r"),
             SelectedPart(role="m", component_id=part.id, ref="M1", reason="r")]
    for i, local in enumerate(sorted(active), start=2):
        extra = CAT.get(extras[local])
        roles[f"m_{local}"] = RoleSpec(category=extra.category, ref=f"X{i}", when=recipe.parts[local].when)
        parts.append(SelectedPart(role=f"m_{local}", component_id=extra.id, ref=f"X{i}", reason="r"))
    template = CircuitTemplate(name="t", roles=roles, connections=expand(recipe, "m", rail, names))
    needs = pin_needs(template, parts, controller, allow_missing=True)
    pin_map, unresolved = assign_pins_detailed(controller, needs, wifi=False)
    wires = build_circuit(template, parts, pin_map, CAT, allow_unresolved=True, unresolved_nets=unresolved)
    return wires, {p.ref: CAT.get(p.component_id) for p in parts}


# ── converter + vocabulary ───────────────────────────────────────────────────
def test_shipped_workbook_converts_to_68_parts_without_problems():
    catalogue, errors = build_catalogue(read_xlsx_sheets(BACKEND / "data" / "raw" / "component_specs.xlsx"))
    assert errors == []
    ids = {c["id"] for c in catalogue["components"]}
    assert len(ids) == 68 and NEW_PARTS <= ids


def test_new_parts_are_tier_b_with_the_new_categories_and_interfaces():
    assert all(CAT.get(i).tier == "B" for i in NEW_PARTS)
    assert {CAT.get(i).category for i in NEW_PARTS} >= {
        "bluetooth_module", "gps_module", "gas_sensor", "current_sensor", "load_cell_amp", "imu", "heart_rate_sensor",
        "motor_driver"}
    assert CAT.get("hx711_module").interface == CAT.get("tm1637_display").interface == "clocked_serial"
    assert CAT.get("l298n_module").interface == CAT.get("tb6612fng_module").interface == "motor_driver"
    assert [c.id for c in CAT.by_capability("act.drive_motor", tier="B")] == ["l298n_module", "tb6612fng_module"]


def test_new_spec_fields_are_stored_as_is_with_provenance():
    mq2, l298n, tb = CAT.get("mq2_module"), CAT.get("l298n_module"), CAT.get("tb6612fng_module")
    assert mq2.specs["heater_power_max_mw"].value == 900
    derived = mq2.specs["current_max_ma"]  # heater power ÷ 5 V, calculated in the workbook
    assert (derived.value, derived.extraction_method, derived.source_page) == (180, "derived", 1)
    assert (tb.specs["motor_supply_min"].value, tb.specs["motor_supply_max"].value) == (2.5, 13.5)
    assert l298n.specs["motor_supply_max"].value == 46 and "motor_supply_min" not in l298n.specs
    assert CAT.get("acs712_module").specs["sensitivity_mv_per_a"].value == 185
    assert CAT.get("neo6m_gps").specs["uart_baud_default"].value == 9600


def test_pwm_pins_are_lists_so_the_uno_and_nano_have_pwm_too():
    for cid in ("arduino_uno_r3", "arduino_nano", "arduino_mega_2560", "rpi_pico"):
        assert isinstance(CAT.get(cid).specs["pwm_pins"].value, list), cid
    assert "D3" in UNO.specs["pwm_pins"].value


# ── controllers ──────────────────────────────────────────────────────────────
def test_mega_pins_come_from_its_specs():
    needs = [("SDA", "i2c_sda"), ("SCL", "i2c_scl"), *[(f"A{i}", "adc") for i in range(16)], ("P", "pwm"),
             ("I", "din"), ("O", "dout")]
    pins, unresolved = assign_pins_detailed(MEGA, needs, wifi=False)
    assert unresolved == {} and (pins["SDA"], pins["SCL"]) == ("D20", "D21")
    assert sorted(pins[f"A{i}"] for i in range(16)) == sorted(f"A{i}" for i in range(16))
    assert pins["P"] in MEGA.specs["pwm_pins"].value
    assert not {"D0", "D1"} & set(pins.values())  # forbidden (USB serial)
    assert logic_condition(MEGA) == "logic_5v" and rail_pin(MEGA, "@5V") == rail_pin(MEGA, "@VLOGIC") == "5V"


def test_pico_pins_come_from_its_specs():
    pins, unresolved = assign_pins_detailed(PICO, [("SDA", "i2c_sda"), ("SCL", "i2c_scl"), ("A", "adc"), ("B", "adc"),
                                                   ("C", "adc"), ("P", "pwm"), ("D", "dout")], wifi=False)
    assert unresolved == {} and (pins["SDA"], pins["SCL"]) == ("GP4", "GP5")
    assert {pins["A"], pins["B"], pins["C"]} == {"GP26", "GP27", "GP28"}  # only three ADC pins
    assert logic_condition(PICO) == "logic_3v3" and rail_pin(PICO, "@VLOGIC") == "3V3" and rail_pin(PICO, "@5V") == "VBUS"
    with pytest.raises(Exception, match="No free adc pin"):
        assign_pins_detailed(PICO, [(f"A{i}", "adc") for i in range(4)], wifi=False)


def test_pico_vsys_is_checked_against_its_vin_range():
    battery = with_specs(CAT.get("psu_5v_2a"))
    [r] = results([w("PS1.V+", "U1.VSYS", "VSYS"), w("PS1.GND", "U1.GND", "GND")], {"U1": PICO, "PS1": battery},
                  "R01_supply_voltage")
    assert r.status == "PASS" and "1.8–5.5 V" in r.message


# ── recipes ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("interface", ["clocked_serial", "motor_driver", "uart_module"])
def test_new_recipes_load(interface):
    assert load_recipe(interface).interface == interface


def test_pin_choices():
    mq2, tb, l298n = CAT.get("mq2_module"), CAT.get("tb6612fng_module"), CAT.get("l298n_module")
    assert choose_pin("AOUT|AO|OUT", mq2) == "AO"
    assert choose_pin("AOUT|AO|OUT", CAT.get("soil_cap_v12")) == "AOUT"  # existing parts keep their pin
    assert choose_pin("STBY?", tb) == "STBY" and choose_pin("STBY?", l298n) is None
    assert choose_pin("NOPE|ALSO_NOPE", mq2) == "NOPE"  # reported as an unknown pin, never guessed
    assert choose_pin("@GND", mq2) == "@GND"


def test_optional_pin_cannot_claim_a_controller_signal_pin(tmp_path):
    import yaml
    data = yaml.safe_load((BACKEND / "data" / "recipes" / "digital_sensor.yaml").read_text(encoding="utf-8"))
    data["connections"][2] = ["self.OUT?", "controller.@DIN", "{ID}"]
    (tmp_path / "digital_sensor.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(RecipeError, match="optional pin"):
        load_recipe("digital_sensor", tmp_path)


@pytest.mark.parametrize("part_id, clock, data", [("hx711_module", "SCK", "DT"), ("tm1637_display", "CLK", "DIO")])
def test_clocked_serial_gets_two_free_digital_pins(part_id, clock, data):
    wires, _ = wire_with_recipe(part_id, ESP32)
    got = {(x.from_pin, x.net): x.to_pin for x in wires}
    assert not any(x.unresolved for x in wires)
    assert got[(clock, "M_CLK")] != got[(data, "M_DATA")]
    caps = PinCapabilities(ESP32)
    for pin in (got[(clock, "M_CLK")], got[(data, "M_DATA")]):  # output-capable, never forbidden or input-only
        assert caps.can(pin, "dout", wifi=False) and pin not in caps.strapping
    assert got[("VCC", "VCC_LOGIC")] == "3V3" and got[("GND", "GND")] == "GND"


def test_tb6612_motor_driver_wiring():
    wires, parts = wire_with_recipe("tb6612fng_module", UNO, extras={"power": "psu_5v_2a"})
    by_pin = {(x.from_ref, x.from_pin): (x.to_ref, x.to_pin) for x in wires}
    assert not any(x.unresolved for x in wires)
    assert by_pin[("M1", "VM")] == ("X2", "V+")  # motor supply from the load supply, not a GPIO or the 5 V pin
    assert by_pin[("M1", "VCC")] == ("U1", "+5V") and by_pin[("M1", "STBY")] == ("U1", "+5V")  # STBY tied high
    assert by_pin[("M1", "PWMA")][1] in UNO.specs["pwm_pins"].value
    assert {by_pin[("M1", "AIN1")][1], by_pin[("M1", "AIN2")][1]} <= {f"D{i}" for i in range(2, 14)}
    r01 = results(wires, parts, "R01_supply_voltage")
    assert all(r.status == "PASS" for r in r01)
    assert sum("allowed 2.5–13.5 V" in r.message for r in r01) == 1  # VM: the motor range, not the logic range
    assert sum("allowed 2.7–5.5 V" in r.message for r in r01) == 1  # VCC: the logic range


def test_l298n_motor_driver_wiring_and_unknown_motor_minimum():
    wires, parts = wire_with_recipe("l298n_module", UNO, extras={"power": "psu_5v_2a"})
    pins = {x.from_pin for x in wires if x.from_ref == "M1"}
    assert {"5V", "GND", "12V", "IN1", "IN2", "ENA"} == pins and "STBY" not in pins  # no STBY on the L298N
    assert not any(x.unresolved for x in wires)
    r01 = results(wires, parts, "R01_supply_voltage")
    [motor] = [r for r in r01 if "motor_supply_min" in r.message]
    assert motor.status == "UNKNOWN"  # the logic range (4.5–7 V) is never used for the 12V pin
    assert any(r.status == "PASS" and "allowed 4.5–7 V" in r.message for r in r01)  # the 5V logic pin


def test_uart_module_on_a_5v_controller_gets_the_rx_divider():
    wires, parts = wire_with_recipe("hc05_bluetooth", UNO, extras={"rx_divider": "res_1k_2k"})
    assert ("X2", "MID", "M1", "RXD") in {(x.from_ref, x.from_pin, x.to_ref, x.to_pin) for x in wires}
    assert not [r for r in results(wires, parts, "R12_signal_level") if r.status == "FAIL"]


def test_uart_module_on_a_3v3_controller_is_wired_directly():
    wires, parts = wire_with_recipe("neo6m_gps", ESP32, extras={"rx_divider": "res_1k_2k"})
    assert {(x.from_pin, x.to_ref) for x in wires} >= {("TX", "U1"), ("RX", "U1")}
    assert all(x.from_ref != "X2" for x in wires)  # no divider at 3.3 V
    assert not [r for r in results(wires, parts, "R12_signal_level") if r.status == "FAIL"]


# ── rules on the new parts ───────────────────────────────────────────────────
def test_r12_flags_a_5v_output_into_a_3v3_uart_rx():
    hc05 = CAT.get("hc05_bluetooth")
    circuit = [w("BT1.VCC", "U1.+3V3", "VCC_3V3"), w("BT1.GND", "U1.GND", "GND"),
               w("BT1.TXD", "U1.D2", "BT_TX"), w("U1.D3", "BT1.RXD", "BT_RX")]
    fails = [r for r in results(circuit, {"U1": UNO, "BT1": hc05}, "R12_signal_level") if r.status == "FAIL"]
    assert len(fails) == 1 and "U1.D3 → BT1.RXD: 5 V controller output into a 3.3 V input" in fails[0].message
    assert "res_1k_2k" in fails[0].fix
    same_on_esp32 = [w("BT1.GND", "U1.GND", "GND"), w("BT1.TXD", "U1.GPIO16", "BT_TX"), w("U1.GPIO17", "BT1.RXD", "BT_RX")]
    assert all(r.status == "PASS" for r in results(same_on_esp32, {"U1": ESP32, "BT1": hc05}, "R12_signal_level"))


@pytest.mark.parametrize("controller, adc, logic", [(ESP32, "GPIO32", 3.3), (PICO, "GP26", 3.3)])
def test_r12_flags_a_5v_mq2_into_a_3v3_adc(controller, adc, logic):
    circuit = [w("S1.GND", "U1.GND", "GND"), w("S1.AO", f"U1.{adc}", "GAS")]
    [r] = results(circuit, {"U1": controller, "S1": CAT.get("mq2_module")}, "R12_signal_level")
    assert r.status == "FAIL" and f"5 V signal into {logic:g} V logic" in r.message


def test_r09_counts_the_mq2_heater_current():
    mq2 = CAT.get("mq2_module")
    circuit = [w("PS1.V+", "S1.VCC", "VCC_5V"), w("PS1.GND", "S1.GND", "GND")]
    small = with_specs(CAT.get("psu_5v_2a"), max_current_a=0.1)
    [r] = results(circuit, {"PS1": small, "S1": mq2}, "R09_power_budget")
    assert r.status == "FAIL" and "loads 180 mA vs 100 mA" in r.message
    [ok] = results(circuit, {"PS1": with_specs(CAT.get("psu_5v_2a"), max_current_a=1), "S1": mq2}, "R09_power_budget")
    assert ok.status == "PASS" and "180 mA" in ok.message


@pytest.mark.parametrize("controller, rail, status", [(ESP32, "3V3", "UNKNOWN"), (UNO, "+5V", "WARN")])
def test_r01_hc05_without_a_module_supply_range_is_never_pass(controller, rail, status):
    hc05 = CAT.get("hc05_bluetooth")
    assert "supply_min" not in hc05.specs and "supply_max" not in hc05.specs
    [r] = results([w("BT1.VCC", f"U1.{rail}", "VCC"), w("BT1.GND", "U1.GND", "GND")], {"U1": controller, "BT1": hc05},
                  "R01_supply_voltage")
    assert r.status == status
    if status == "UNKNOWN":  # inside the bare chip's 3.1–4.2 V, but the breakout's own range is unknown
        assert "missing spec: supply_min on BT1 (hc05_bluetooth)" in r.message and "seller page" in r.fix
