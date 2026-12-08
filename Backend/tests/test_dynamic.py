"""Mode B (dynamic generation) on the fixture catalogue (tests/modeb_catalogue.py)."""

import pytest

from Backend.app.catalogue import Catalogue
from Backend.app.config import Settings
from Backend.app.design.dynamic import FIRMWARE_NOTE, WOKWI_NOTE, generate_dynamic
from Backend.app.design.models import DecomposedBlock, Decomposition, DesignStatus, HardwareDesign
from Backend.app.llm import LLMClient
from Backend.app.pipeline import PipelineError
from Backend.app.schemas import Component, Spec
from Backend.tests.modeb_catalogue import modeb_catalogue

CAT = modeb_catalogue()
MOCK = LLMClient(Settings(llm_mode="mock"))  # explicit: the module-scoped fixture runs before conftest's mock_mode
ESP32_ADC1 = {"GPIO32", "GPIO33", "GPIO34", "GPIO35", "GPIO36", "GPIO39"}


def dec(*caps, name="Test design", **kw) -> Decomposition:
    return Decomposition(project_name=name, blocks=[DecomposedBlock(label=c, capability=c) for c in caps], **kw)


def run(d: Decomposition, catalogue: Catalogue = CAT, **kw):
    return generate_dynamic(d, llm=MOCK, catalogue=catalogue, cite=False, **kw)


def statuses(result, rule_prefix):
    return {c.status for c in result.checks if c.rule_id.startswith(rule_prefix)}


def wire(result, ref, pin):
    return next(w for w in result.wiring if (w.from_ref, w.from_pin) == (ref, pin))


def replace(catalogue: Catalogue, component_id: str, **update) -> Catalogue:
    parts = [c.model_copy(update=update) if c.id == component_id else c for c in catalogue.all()]
    return Catalogue(parts)


# ── plant monitor ────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def plant():
    d = dec("sense.soil_moisture", "sense.temperature", "sense.humidity", "sense.light", "comm.wifi",
            name="Plant monitor", wifi=True, controller_preference="esp32")
    return run(d, explain_fixture="explain_plant_monitor")


def test_plant_monitor_selects_every_role(plant):
    assert plant.mode == "dynamic" and plant.project_type is None
    roles = {r.role_id: r for r in plant.design.roles}
    assert all(r.selection_status == "SELECTED" for r in roles.values())
    assert roles["controller"].selected_component_id == "esp32_devkit_v1"
    assert roles["soil_moisture"].selected_component_id == "soil_cap_v12"
    # one combined part covers temperature and humidity
    assert roles["temperature"].selected_component_id == "test_th_i2c" and "humidity" not in roles
    blocks = {b.capability: b.role_id for b in plant.design.blocks}
    assert blocks == {"sense.soil_moisture": "soil_moisture", "sense.temperature": "temperature",
                      "sense.humidity": "temperature", "sense.light": "light", "comm.wifi": "controller"}


def test_plant_monitor_i2c_parts_share_the_bus(plant):
    i2c_refs = [p.ref for p in plant.parts if p.component_id in ("test_th_i2c", "test_light_i2c")]
    assert len(i2c_refs) == 2
    for ref in i2c_refs:
        assert (wire(plant, ref, "SDA").to_pin, wire(plant, ref, "SDA").net) == ("GPIO21", "SDA")
        assert (wire(plant, ref, "SCL").to_pin, wire(plant, ref, "SCL").net) == ("GPIO22", "SCL")
    assert statuses(plant, "R11") == {"PASS"}


def test_plant_monitor_soil_sensor_on_adc1_and_no_fail(plant):
    soil = next(p for p in plant.parts if p.component_id == "soil_cap_v12")
    assert wire(plant, soil.ref, "AOUT").to_pin in ESP32_ADC1
    assert statuses(plant, "R07") == {"PASS"}
    assert not any(c.status == "FAIL" for c in plant.checks)
    assert not any(w.unresolved for w in plant.wiring)
    assert plant.design.status == DesignStatus.VALIDATED_WITH_WARNINGS  # some specs unknown, never "validated"


def test_plant_monitor_has_no_firmware_or_wokwi(plant):
    assert plant.firmware == {} and plant.wokwi_diagram == {}
    assert plant.firmware_note == FIRMWARE_NOTE and plant.simulation_notes == [WOKWI_NOTE]
    assert plant.explanation.startswith("This design watches a plant")  # explain_plant_monitor fixture


def test_plant_monitor_design_round_trips(plant):
    assert HardwareDesign.model_validate_json(plant.design.model_dump_json()) == plant.design
    assert plant.design.pin_map == plant.pin_map and plant.design.connections == plant.wiring


# ── second project: temperature alarm ────────────────────────────────────────
def test_temperature_alarm_with_display_and_buzzer():
    result = run(dec("sense.temperature", "act.display_text", "act.sound_alert", name="Temperature alarm"))
    chosen = {p.role: p.component_id for p in result.parts}
    assert chosen["temperature"] == "test_th_i2c" and chosen["display_text"] == "test_display_i2c"
    assert chosen["sound_alert"] == "buzzer_active_5v"
    buzzer = next(p for p in result.parts if p.role == "sound_alert")
    assert wire(result, buzzer.ref, "+").to_pin == result.pin_map["SOUND_ALERT"]
    assert statuses(result, "R11") == {"PASS"}  # 0x44 and 0x3c on one bus
    assert not any(c.status == "FAIL" for c in result.checks)
    assert result.design.status == DesignStatus.VALIDATED_WITH_WARNINGS
    assert "Firmware is not generated" in result.explanation  # deterministic fallback (no fixture)


# ── unsupported / missing parts ──────────────────────────────────────────────
def test_missing_capability_goes_to_unsupported():
    d = dec("act.sound_alert", "sense.gas_level", name="Gas alarm", unsupported=["detect gas"])
    result = run(d)
    assert result.unsupported == ["detect gas", "sense.gas_level"]
    assert result.design.unsupported_requirements == result.unsupported
    assert any("detect gas" in n for n in result.notes)
    assert "Not supported" in result.explanation and "detect gas" in result.explanation
    assert [p.role for p in result.parts] == ["controller", "sound_alert"]


def test_role_without_tier_a_part_needs_review_and_suggests_tier_b():
    result = run(dec("sense.pressure", "sense.light"))
    roles = {r.role_id: r for r in result.design.roles}
    assert roles["pressure"].selection_status == "NO_TIER_A_MATCH"
    assert roles["pressure"].suggestions == ["bme280_module", "bmp280_module", "test_pressure_partial"]
    assert roles["light"].selection_status == "SELECTED"  # the rest still goes ahead
    assert result.design.status == DesignStatus.NEEDS_HUMAN_REVIEW
    assert statuses(result, "R13") == {"WARN"}
    assert "partial-data options: bme280_module, bmp280_module, test_pressure_partial" in result.explanation


def test_too_many_analog_sensors_is_a_clear_error():
    d = dec(*["sense.soil_moisture"] * 7, wifi=True, controller_preference="esp32")
    with pytest.raises(PipelineError) as err:
        run(d)
    assert err.value.error_code == "pin_assignment_failed" and err.value.status_code == 422
    assert "No free adc pin" in err.value.message


def test_two_sensors_of_one_kind_get_two_roles():
    result = run(dec("sense.soil_moisture", "sense.soil_moisture", wifi=True))
    soil = [p for p in result.parts if p.component_id == "soil_cap_v12"]
    assert len(soil) == 2 and len({wire(result, p.ref, "AOUT").to_pin for p in soil}) == 2


# ── rules on dynamic circuits ────────────────────────────────────────────────
def test_5v_module_into_esp32_without_shifter_fails_r12():
    result = run(dec("sense.touch", controller_preference="esp32"))
    touch = next(p for p in result.parts if p.component_id == "test_touch_5v")
    assert wire(result, touch.ref, "VCC").net == "VCC_5V"  # supply range picks the 5 V rail
    r12 = [c for c in result.checks if c.rule_id == "R12_signal_level"]
    assert [c.status for c in r12] == ["FAIL"] and r12[0].fix == "add a level shifter or divider"
    assert result.design.status == DesignStatus.FAILED
    assert any("compatible" in w for w in touch.warnings)


def test_ultrasonic_on_esp32_uses_the_echo_divider():
    result = run(dec("sense.distance", controller_preference="esp32"))
    assert "res_1k_2k" in {p.component_id for p in result.parts}
    assert "FAIL" not in statuses(result, "R12") | statuses(result, "R02")


def test_switched_load_recipe_matches_irrigation_wiring():
    result = run(dec("act.pump_water", "act.pump_water"))
    ids = [p.component_id for p in result.parts]
    assert ids.count("irlz44n") == 2 and ids.count("diode_1n4007") == 2
    assert ids.count("psu_5v_2a") == 1  # shared supply
    assert "irf520_module" not in ids  # not logic-level
    assert statuses(result, "R05") == {"PASS"} and "FAIL" not in {c.status for c in result.checks}


def test_missing_i2c_pin_spec_is_unresolved_not_guessed():
    esp = CAT.get("esp32_devkit_v1")
    specs = {k: v for k, v in esp.specs.items() if not k.startswith("i2c_")}
    result = run(dec("sense.light", controller_preference="esp32"), replace(CAT, esp.id, specs=specs))
    bus = [w for w in result.wiring if w.net in ("SDA", "SCL")]
    assert bus and all(w.unresolved and "i2c_" in w.reason for w in bus)
    assert result.design.status == DesignStatus.NEEDS_HUMAN_REVIEW


def test_servo_without_pwm_data_is_unresolved():
    result = run(dec("act.rotate_servo", controller_preference="esp32"))
    [control] = [w for w in result.wiring if w.net == "ROTATE_SERVO"]
    assert control.unresolved and "PWM" in control.reason


def test_recipe_part_missing_from_catalogue_is_no_tier_a_match():
    probe = Component(id="test_probe_1w", name="Test 1-Wire probe", category="temp_sensor", tier="A",
                      capabilities=["sense.temperature"], interface="onewire",
                      pins=[{"name": "VCC", "kind": "power_in"}, {"name": "GND", "kind": "gnd"},
                            {"name": "DQ", "kind": "terminal"}])
    catalogue = Catalogue([c for c in CAT.all() if c.id != "test_th_i2c"] + [probe])
    result = run(dec("sense.temperature"), catalogue)
    pullup = result.design.role("temperature_pullup")
    assert pullup.selection_status == "NO_TIER_A_MATCH"
    assert all(w.unresolved for w in result.wiring if "R1" in (w.from_ref, w.to_ref))
    assert result.design.status == DesignStatus.NEEDS_HUMAN_REVIEW


def test_tier_b_controller_is_never_selected():
    cheap = Component(id="test_cheap_mcu", name="Test partial MCU", category="microcontroller", tier="B",
                      price_inr=1, price_source="test")
    result = run(dec("sense.light"), Catalogue([cheap, *CAT.all()]))
    controller = result.design.role("controller")
    assert controller.selected_component_id != "test_cheap_mcu" and "test_cheap_mcu" in controller.suggestions


def test_no_controller_means_everything_needs_review():
    catalogue = Catalogue([c for c in CAT.all() if c.category != "microcontroller"])
    result = run(dec("sense.light"), catalogue)
    assert result.design.role("controller").selection_status == "NO_TIER_A_MATCH"
    assert result.wiring and all(w.unresolved for w in result.wiring)
    assert result.design.status == DesignStatus.NEEDS_HUMAN_REVIEW


def test_ranking_prefers_compatible_then_cheapest():
    extra = Component(id="test_light_cheap", name="Test cheap I2C light sensor", category="light_sensor", tier="A",
                      capabilities=["sense.light"], interface="i2c_module", i2c_address="0x29",
                      price_inr=50, price_source="test",
                      specs={"supply_min": Spec(value=3.0, unit="V", source_field="t"),
                             "supply_max": Spec(value=5.0, unit="V", source_field="t")},
                      pins=CAT.get("test_light_i2c").pins)
    result = run(dec("sense.light"), Catalogue([*CAT.all(), extra]))
    role = result.design.role("light")
    assert role.selected_component_id == "test_light_cheap" and role.candidates == ["test_light_cheap", "test_light_i2c"]
