"""R11–R13 on hand-built circuits (fixture modules from tests/fixtures/nextgen_parts.json)."""

import json
from pathlib import Path

import pytest

from Backend.app.catalogue import load_catalogue
from Backend.app.pipeline import generate
from Backend.app.rules import design_status, run_checks
from Backend.app.schemas import Component, Connection, Requirements

CAT = load_catalogue()
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "nextgen_parts.json"
TEST = {p["id"]: Component.model_validate(p) for p in json.loads(FIXTURE.read_text(encoding="utf-8"))}
ESP32, UNO, DIVIDER = CAT.get("esp32_devkit_v1"), CAT.get("arduino_uno_r3"), CAT.get("res_1k_2k")


def w(a: str, b: str, net: str, unresolved: bool = False) -> Connection:
    (fr, fp), (tr, tp) = a.split(".", 1), b.split(".", 1)
    return Connection(from_ref=fr, from_pin=fp, to_ref=tr, to_pin=tp, net=net, unresolved=unresolved)


def results(circuit, parts, rule_id):
    return [r for r in run_checks(circuit, parts, {"wifi": False}) if r.rule_id == rule_id]


def i2c_device(ref: str) -> list[Connection]:
    return [w(f"{ref}.VCC", "U1.3V3", "VCC"), w(f"{ref}.GND", "U1.GND", "GND"),
            w(f"{ref}.SDA", "U1.GPIO21", "SDA"), w(f"{ref}.SCL", "U1.GPIO22", "SCL")]


# ── R11 I2C address conflict ─────────────────────────────────────────────────
def test_r11_same_address_on_one_bus_fails():
    parts = {"U1": ESP32, "S1": TEST["test_i2c_env_a"], "S2": TEST["test_i2c_env_b"]}
    [r] = results(i2c_device("S1") + i2c_device("S2"), parts, "R11_i2c_address_conflict")
    assert r.status == "FAIL" and "0x76" in r.message and r.components == ["S1", "S2"]
    assert "address" in r.fix


def test_r11_different_addresses_pass():
    parts = {"U1": ESP32, "S1": TEST["test_i2c_env_a"], "D1": TEST["test_i2c_display"]}
    [r] = results(i2c_device("S1") + i2c_device("D1"), parts, "R11_i2c_address_conflict")
    assert r.status == "PASS" and "2 devices" in r.message


def test_r11_missing_address_is_unknown_never_pass():
    parts = {"U1": ESP32, "S1": TEST["test_i2c_env_a"], "S2": TEST["test_i2c_no_address"]}
    [r] = results(i2c_device("S1") + i2c_device("S2"), parts, "R11_i2c_address_conflict")
    assert r.status == "UNKNOWN" and "missing spec: i2c_address on S2 (test_i2c_no_address)" in r.message


def test_r11_same_address_on_separate_buses_pass():
    parts = {"U1": ESP32, "S1": TEST["test_i2c_env_a"], "S2": TEST["test_i2c_env_b"]}
    second_bus = [w("S2.SDA", "U1.GPIO32", "SDA2"), w("S2.SCL", "U1.GPIO33", "SCL2")]
    checks = results(i2c_device("S1") + second_bus, parts, "R11_i2c_address_conflict")
    assert [r.status for r in checks] == ["PASS", "PASS"]


def test_r11_single_device_and_no_devices_pass():
    parts = {"U1": ESP32, "S1": TEST["test_i2c_no_address"]}
    [single] = results(i2c_device("S1"), parts, "R11_i2c_address_conflict")
    assert single.status == "PASS" and "only device" in single.message  # nothing to conflict with
    [none] = results([w("U1.GND", "U1.GND", "GND")], {"U1": ESP32}, "R11_i2c_address_conflict")
    assert none.status == "PASS" and none.message == "no I2C devices"


# ── R12 signal level ─────────────────────────────────────────────────────────
def module(ref: str, out_pin: str, extra: list[Connection] = ()) -> list[Connection]:
    return [w(f"{ref}.VCC", "U1.VIN", "VCC_5V"), w(f"{ref}.GND", "U1.GND", "GND"), *extra]


def test_r12_5v_module_straight_into_esp32_fails():
    parts = {"U1": ESP32, "M1": TEST["test_5v_module"]}
    [r] = results(module("M1", "OUT", [w("M1.OUT", "U1.GPIO4", "SIG")]), parts, "R12_signal_level")
    assert r.status == "FAIL" and "5 V signal into 3.3 V logic" in r.message
    assert r.fix == "add a level shifter or divider"


def test_r12_divider_in_the_path_is_not_a_direct_connection():
    parts = {"U1": ESP32, "M1": TEST["test_5v_module"], "RD1": DIVIDER}
    circuit = module("M1", "OUT", [w("M1.OUT", "RD1.TOP", "SIG_5V"), w("RD1.MID", "U1.GPIO4", "SIG"),
                                  w("RD1.BOT", "U1.GND", "GND")])
    [r] = results(circuit, parts, "R12_signal_level")
    assert r.status == "PASS" and "no module outputs wired directly" in r.message


def test_r12_level_shifter_output_is_trusted():
    shifter = TEST["test_3v3_module"].model_copy(update={"id": "test_shifter", "category": "level_shifter",
                                                          "signal_voltage": 5.0})
    parts = {"U1": ESP32, "LS1": shifter}
    [r] = results(module("LS1", "OUT", [w("LS1.OUT", "U1.GPIO4", "SIG")]), parts, "R12_signal_level")
    assert r.status == "PASS"


def test_r12_matching_levels_pass():
    esp = {"U1": ESP32, "M1": TEST["test_3v3_module"]}
    [r] = results(module("M1", "OUT", [w("M1.OUT", "U1.GPIO4", "SIG")]), esp, "R12_signal_level")
    assert r.status == "PASS"
    uno = {"U1": UNO, "M1": TEST["test_5v_module"]}
    [r] = results(module("M1", "OUT", [w("M1.OUT", "U1.D2", "SIG")]), uno, "R12_signal_level")
    assert r.status == "PASS" and "5 V signal ≤ 5 V logic" in r.message


def test_r12_unknown_signal_voltage_is_unknown():
    parts = {"U1": ESP32, "M1": TEST["test_unknown_level_module"]}
    [r] = results(module("M1", "OUT", [w("M1.OUT", "U1.GPIO4", "SIG")]), parts, "R12_signal_level")
    assert r.status == "UNKNOWN" and "missing spec: signal_voltage on M1" in r.message


def test_r12_unknown_controller_logic_is_unknown():
    no_logic = ESP32.model_copy(update={"specs": {k: v for k, v in ESP32.specs.items() if k != "logic_voltage"}})
    parts = {"U1": no_logic, "M1": TEST["test_3v3_module"]}
    [r] = results(module("M1", "OUT", [w("M1.OUT", "U1.GPIO4", "SIG")]), parts, "R12_signal_level")
    assert r.status == "UNKNOWN" and "logic_voltage" in r.message


# ── R13 unresolved connections ───────────────────────────────────────────────
def test_r13_unresolved_wire_warns_and_needs_review():
    parts = {"U1": ESP32, "M1": TEST["test_3v3_module"]}
    circuit = module("M1", "OUT", [w("M1.OUT", "U1.?", "SIG", unresolved=True)])
    checks = run_checks(circuit, parts, {"wifi": False})
    [r] = [c for c in checks if c.rule_id == "R13_unresolved_connections"]
    assert r.status == "WARN" and "human review" in r.message and r.components == ["M1", "U1"]
    assert design_status(checks) == "NEEDS_HUMAN_REVIEW"


def test_unresolved_wire_never_makes_another_rule_pass():
    """An unresolved ground wire is ignored by the netlist, so R06 still sees M1.GND loose."""
    parts = {"U1": ESP32, "M1": TEST["test_3v3_module"]}
    circuit = [w("M1.VCC", "U1.3V3", "VCC"), w("M1.GND", "U1.GND", "GND", unresolved=True),
               w("M1.OUT", "U1.GPIO4", "SIG")]
    [ground] = results(circuit, parts, "R06_common_ground")
    assert ground.status == "FAIL" and "M1.GND" in ground.message


def test_r13_passes_and_status_ok_without_unresolved_wires():
    parts = {"U1": ESP32, "M1": TEST["test_3v3_module"]}
    checks = run_checks(module("M1", "OUT", [w("M1.OUT", "U1.GPIO4", "SIG")]), parts, {"wifi": False})
    [r] = [c for c in checks if c.rule_id == "R13_unresolved_connections"]
    assert r.status == "PASS" and design_status(checks) == "OK"


@pytest.mark.parametrize("project, controller", [("irrigation", "esp32"), ("water_level_alarm", "arduino_uno"),
                                                 ("motion_light", "esp32")])
def test_mode_a_projects_are_unaffected(project, controller):
    """Template circuits have no I2C, no unresolved wires and never FAIL the new rules."""
    result = generate(Requirements(project_type=project, controller=controller, wifi=False), cite=False)
    new = {c.rule_id: c.status for c in result.checks if c.rule_id[:3] in ("R11", "R12", "R13")}
    assert new["R11_i2c_address_conflict"] == "PASS" and new["R13_unresolved_connections"] == "PASS"
    assert new["R12_signal_level"] in ("PASS", "UNKNOWN")
    assert not any(c.unresolved for c in result.wiring)
    assert design_status(result.checks) == "OK"
