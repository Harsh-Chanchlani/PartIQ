"""Rule checks on hand-built circuits (real catalogue parts, extra specs added only where a test needs them)."""

import pytest

from Backend.app import rules
from Backend.app.catalogue import load_catalogue
from Backend.app.circuit import build_circuit, pin_needs
from Backend.app.pins import assign_pins
from Backend.app.projects import load_template
from Backend.app.rules import RULES, run_checks
from Backend.app.schemas import Connection, Requirements, Spec
from Backend.app.selector import select_parts

CAT = load_catalogue()
ESP32, UNO = CAT.get("esp32_devkit_v1"), CAT.get("arduino_uno_r3")
PUMP, SOIL, PSU = CAT.get("pump_mini_5v"), CAT.get("soil_cap_v12"), CAT.get("psu_5v_2a")
IRLZ, IRF, DIODE, HCSR = CAT.get("irlz44n"), CAT.get("irf520_module"), CAT.get("diode_1n4007"), CAT.get("hc_sr04")


def w(a: str, b: str, net: str) -> Connection:
    (fr, fp), (tr, tp) = a.split(".", 1), b.split(".", 1)
    return Connection(from_ref=fr, from_pin=fp, to_ref=tr, to_pin=tp, net=net)


def with_specs(component, **specs):
    """Copy of a catalogue part with extra test specs: name=(value, unit)."""
    extra = {k: Spec(value=v[0], unit=v[1], source_field=k) for k, v in specs.items()}
    return component.model_copy(update={"specs": {**component.specs, **extra}})


def results(circuit, parts, rule_id, wifi=False):
    return [r for r in run_checks(circuit, parts, {"wifi": wifi}) if r.rule_id == rule_id]


def statuses(circuit, parts, rule_id, wifi=False):
    return {r.status for r in results(circuit, parts, rule_id, wifi)}


# ── required scenarios ───────────────────────────────────────────────────────
def test_pump_directly_on_gpio_fails_r03():
    circuit = [w("M1.+", "U1.GPIO23", "PUMP"), w("M1.-", "U1.GND", "GND")]
    found = results(circuit, {"U1": ESP32, "M1": PUMP}, "R03_gpio_current")
    assert [r.status for r in found] == ["FAIL"]
    assert found[0].fix == "add a MOSFET/transistor driver" and "M1" in found[0].components


def test_soil_sensor_on_adc2_with_wifi_fails_r07():
    circuit = [w("S1.AOUT", "U1.GPIO4", "MOISTURE"), w("S1.VCC", "U1.3V3", "VCC"), w("S1.GND", "U1.GND", "GND")]
    parts = {"U1": ESP32, "S1": SOIL}
    fail = results(circuit, parts, "R07_adc_pin", wifi=True)
    assert [r.status for r in fail] == ["FAIL"] and "ADC2" in fail[0].message and "ADC1" in fail[0].fix
    assert statuses(circuit, parts, "R07_adc_pin", wifi=False) == {"PASS"}  # ADC2 is fine without Wi-Fi


def test_two_ground_nets_fail_r06():
    circuit = [
        w("S1.GND", "U1.GND", "GND"),
        w("S1.VCC", "U1.3V3", "VCC"),
        w("PS1.V+", "M1.+", "PUMP_POS"),
        w("PS1.GND", "Q1.S", "GND2"),  # pump supply ground never joins the controller ground
        w("Q1.D", "M1.-", "PUMP_NEG"),
    ]
    found = results(circuit, {"U1": ESP32, "S1": SOIL, "PS1": PSU, "M1": PUMP, "Q1": IRLZ}, "R06_common_ground")
    assert [r.status for r in found] == ["FAIL"] and "2 separate ground nets" in found[0].message


def test_missing_pump_current_is_unknown_not_pass_r09():
    psu = with_specs(PSU, max_current_a=(2, "A"))
    circuit = [w("PS1.V+", "M1.+", "PUMP_POS"), w("PS1.GND", "M1.-", "GND")]
    found = results(circuit, {"PS1": psu, "M1": PUMP}, "R09_power_budget")
    assert [r.status for r in found] == ["UNKNOWN"]
    assert "missing spec: rated_current_ma on M1 (pump_mini_5v)" in found[0].message


@pytest.mark.parametrize("project_type,req", [
    ("irrigation", {"wifi": True, "controller": "esp32"}),
    ("irrigation", {"wifi": False, "controller": "arduino_uno"}),
    ("water_level_alarm", {"controller": "esp32"}),
    ("water_level_alarm", {"controller": "arduino_uno"}),
    ("motion_light", {}),
])
def test_generated_circuits_have_no_fail(project_type, req):
    template = load_template(project_type)
    requirements = Requirements(project_type=project_type, **{"wifi": False, **req})
    parts = select_parts(requirements, template, CAT, cite=False)
    controller = CAT.get(parts[0].component_id)
    pin_map = assign_pins(controller, pin_needs(template, parts, controller), requirements.wifi)
    circuit = build_circuit(template, parts, pin_map, CAT)
    found = run_checks(circuit, {p.ref: CAT.get(p.component_id) for p in parts}, {"wifi": requirements.wifi})
    assert {r.rule_id for r in found} == set(RULES)
    assert [r for r in found if r.status == "FAIL"] == []
    assert not any(r.message.startswith("rule error") for r in found)


# ── run_checks framework ─────────────────────────────────────────────────────
def test_rules_registered_in_order():
    assert len(RULES) == 13 and all(k.startswith(f"R{i:02d}_") for i, k in enumerate(RULES, 1))


def test_crashing_rule_becomes_unknown(monkeypatch):
    def boom(circuit, parts, ctx):
        raise RuntimeError("kaboom")

    monkeypatch.setitem(RULES, "R99_broken", boom)
    found = [r for r in run_checks([], {}, {}) if r.rule_id == "R99_broken"]
    assert found[0].status == "UNKNOWN" and "kaboom" in found[0].message


def test_duplicate_rule_id_rejected():
    with pytest.raises(ValueError):
        rules.rule("R01_supply_voltage")(lambda c, p, x: [])


# ── R01 supply voltage ───────────────────────────────────────────────────────
def test_r01_out_of_range_fails_and_in_range_passes():
    five_volt_only = with_specs(SOIL, supply_min=(4.5, "V"), supply_max=(5.5, "V"))
    on_3v3 = [w("S1.VCC", "U1.3V3", "VCC"), w("S1.GND", "U1.GND", "GND")]
    assert statuses(on_3v3, {"U1": ESP32, "S1": five_volt_only}, "R01_supply_voltage") == {"FAIL"}
    on_5v = [w("S1.VCC", "U1.VIN", "VCC"), w("S1.GND", "U1.GND", "GND")]
    assert statuses(on_5v, {"U1": ESP32, "S1": five_volt_only}, "R01_supply_voltage") == {"PASS"}


def test_r01_missing_supply_spec_is_unknown():
    found = results([w("S1.VCC", "U1.3V3", "VCC")], {"U1": ESP32, "S1": SOIL}, "R01_supply_voltage")
    assert [r.status for r in found] == ["UNKNOWN"] and found[0].message.startswith("missing spec: supply_min on S1")


# ── R02 logic level ──────────────────────────────────────────────────────────
def test_r02_5v_echo_straight_into_esp32_fails():
    hc = with_specs(HCSR, output_high_v=(5, "V"))
    found = results([w("US1.ECHO", "U1.GPIO4", "ECHO")], {"U1": ESP32, "US1": hc}, "R02_logic_level")
    assert [r.status for r in found] == ["FAIL"] and "divider" in found[0].fix
    assert statuses([w("US1.ECHO", "U1.D2", "ECHO")], {"U1": UNO, "US1": hc}, "R02_logic_level") == {"PASS"}


def test_r02_divider_is_computed_from_resistor_specs():
    hc = with_specs(HCSR, output_high_v=(5, "V"))
    circuit = [w("US1.ECHO", "RD1.TOP", "ECHO_5V"), w("RD1.MID", "U1.GPIO4", "ECHO"), w("RD1.BOT", "U1.GND", "GND")]
    divider = CAT.get("res_1k_2k")
    assert statuses(circuit, {"U1": ESP32, "US1": hc, "RD1": divider}, "R02_logic_level") == {"UNKNOWN"}
    good = with_specs(divider, r_top_ohm=(1000, "Ω"), r_bottom_ohm=(2000, "Ω"))
    assert statuses(circuit, {"U1": ESP32, "US1": hc, "RD1": good}, "R02_logic_level") == {"PASS"}  # 3.33 V
    bad = with_specs(divider, r_top_ohm=(1000, "Ω"), r_bottom_ohm=(10000, "Ω"))
    assert statuses(circuit, {"U1": ESP32, "US1": hc, "RD1": bad}, "R02_logic_level") == {"FAIL"}  # 4.5 V


# ── R03 GPIO current ─────────────────────────────────────────────────────────
def test_r03_small_load_on_gpio_uses_controller_limit():
    buzzer = CAT.get("buzzer_active_5v")
    circuit = [w("BZ1.+", "U1.D4", "BUZZER"), w("BZ1.-", "U1.GND", "GND")]
    assert statuses(circuit, {"U1": UNO, "BZ1": buzzer}, "R03_gpio_current") == {"UNKNOWN"}
    assert statuses(circuit, {"U1": UNO, "BZ1": with_specs(buzzer, rated_current_ma=(15, "mA"))}, "R03_gpio_current") == {"PASS"}
    assert statuses(circuit, {"U1": UNO, "BZ1": with_specs(buzzer, rated_current_ma=(30, "mA"))}, "R03_gpio_current") == {"FAIL"}
    # ESP32 has only a *typical* source current in the catalogue: 20 mA is used as a safe limit, above it WARN
    esp = [w("BZ1.+", "U1.GPIO4", "BUZZER")]
    assert "gpio_max_current_ma" not in ESP32.specs and "gpio_source_current_typical_ma" in ESP32.specs
    assert statuses(esp, {"U1": ESP32, "BZ1": with_specs(buzzer, rated_current_ma=(15, "mA"))}, "R03_gpio_current") == {"PASS"}
    assert statuses(esp, {"U1": ESP32, "BZ1": with_specs(buzzer, rated_current_ma=(30, "mA"))}, "R03_gpio_current") == {"WARN"}


# ── R04 driver rating ────────────────────────────────────────────────────────
def _driver_circuit():
    return [w("U1.GPIO4", "Q1.G", "GATE"), w("Q1.D", "M1.-", "PUMP_NEG"), w("Q1.S", "U1.GND", "GND"), w("M1.+", "PS1.V+", "PUMP_POS")]


def test_r04_gate_threshold():
    parts = {"U1": ESP32, "M1": with_specs(PUMP, rated_current_ma=(200, "mA")), "PS1": PSU}
    assert statuses(_driver_circuit(), {**parts, "Q1": IRLZ}, "R04_driver_rating") == {"PASS"}
    irf = {r.status: r for r in results(_driver_circuit(), {**parts, "Q1": IRF}, "R04_driver_rating")}
    assert "FAIL" in irf and "logic-level" in irf["FAIL"].fix  # V_GS(th) up to 4 V > 3.3 V


def test_r04_current_rating_and_unknown_load():
    unknown = results(_driver_circuit(), {"U1": ESP32, "M1": PUMP, "PS1": PSU, "Q1": IRLZ}, "R04_driver_rating")
    assert any(r.status == "UNKNOWN" and "rated_current_ma on M1" in r.message for r in unknown)
    huge = {"U1": ESP32, "M1": with_specs(PUMP, rated_current_ma=(60000, "mA")), "PS1": PSU, "Q1": IRLZ}
    assert "FAIL" in statuses(_driver_circuit(), huge, "R04_driver_rating")  # 60 A > IRLZ44N 47 A


# ── R05 flyback ──────────────────────────────────────────────────────────────
def test_r05_flyback_orientation():
    base = _driver_circuit()
    parts = {"U1": ESP32, "M1": PUMP, "PS1": PSU, "Q1": IRLZ, "D1": DIODE}
    good = base + [w("D1.Cathode", "M1.+", "PUMP_POS"), w("D1.Anode", "M1.-", "PUMP_NEG")]
    assert statuses(good, parts, "R05_flyback") == {"PASS"}
    reversed_ = base + [w("D1.Anode", "M1.+", "PUMP_POS"), w("D1.Cathode", "M1.-", "PUMP_NEG")]
    assert statuses(reversed_, parts, "R05_flyback") == {"FAIL"}
    assert statuses(base, parts, "R05_flyback") == {"WARN"}
    builtin = with_specs(IRLZ, has_flyback=(True, None))
    assert statuses(base, {**parts, "Q1": builtin}, "R05_flyback") == {"PASS"}


# ── R08 forbidden / strapping ────────────────────────────────────────────────
def test_r08_forbidden_and_strapping():
    led_r = CAT.get("res_220")
    assert statuses([w("R1.1", "U1.GPIO6", "X")], {"U1": ESP32, "R1": led_r}, "R08_forbidden_pins") == {"FAIL"}
    assert statuses([w("R1.1", "U1.GPIO0", "X")], {"U1": ESP32, "R1": led_r}, "R08_forbidden_pins") == {"WARN"}
    assert statuses([w("R1.1", "U1.GPIO13", "X")], {"U1": ESP32, "R1": led_r}, "R08_forbidden_pins") == {"PASS"}


# ── R09 power budget ─────────────────────────────────────────────────────────
def test_r09_budget_pass_and_fail():
    circuit = [w("PS1.V+", "M1.+", "PUMP_POS"), w("PS1.GND", "M1.-", "GND")]
    psu = with_specs(PSU, max_current_a=(2, "A"))
    assert statuses(circuit, {"PS1": psu, "M1": with_specs(PUMP, rated_current_ma=(250, "mA"))}, "R09_power_budget") == {"PASS"}
    assert statuses(circuit, {"PS1": psu, "M1": with_specs(PUMP, rated_current_ma=(3000, "mA"))}, "R09_power_budget") == {"FAIL"}
    assert statuses(circuit, {"PS1": PSU, "M1": with_specs(PUMP, rated_current_ma=(250, "mA"))}, "R09_power_budget") == {"UNKNOWN"}


# ── R10 unconnected pins ─────────────────────────────────────────────────────
def test_r10_required_pins():
    circuit = [w("S1.VCC", "U1.3V3", "VCC"), w("S1.GND", "U1.GND", "GND")]
    esp = ESP32.model_copy(update={"specs": {k: v for k, v in ESP32.specs.items() if k != "required_pins"}})
    parts = {"U1": esp, "S1": with_specs(SOIL, required_pins=("VCC, GND, AOUT", None))}
    found = {r.status: r for r in results(circuit, parts, "R10_unconnected_pins")}
    assert "AOUT" in found["WARN"].message
    assert "UNKNOWN" in found and "U1 (esp32_devkit_v1)" in found["UNKNOWN"].message  # required_pins removed above
    full = circuit + [w("S1.AOUT", "U1.GPIO32", "MOISTURE")]
    assert "PASS" in statuses(full, parts, "R10_unconnected_pins")
