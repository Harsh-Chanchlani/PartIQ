import pytest

from Backend.app.catalogue import Catalogue, load_catalogue
from Backend.app.circuit import CircuitError, build_circuit, pin_needs, unknown_pins
from Backend.app.pins import assign_pins
from Backend.app.projects import load_template
from Backend.app.schemas import Requirements
from Backend.app.selector import select_parts

CAT = load_catalogue()


def _build(project_type, **req):
    template = load_template(project_type)
    requirements = Requirements(project_type=project_type, **{"wifi": False, **req})
    parts = select_parts(requirements, template, CAT, cite=False)
    controller = CAT.get(parts[0].component_id)
    pin_map = assign_pins(controller, pin_needs(template, parts, controller), requirements.wifi)
    return template, parts, pin_map, build_circuit(template, parts, pin_map, CAT)


def _edges(connections):
    return {(c.from_ref, c.from_pin, c.to_ref, c.to_pin, c.net) for c in connections}


def test_irrigation_low_side_switch_topology():
    _, _, pin_map, conns = _build("irrigation", wifi=True, controller="esp32")
    edges = _edges(conns)
    assert pin_map == {"MOISTURE": "GPIO32", "PUMP_CTRL": "GPIO4"}
    assert ("S1", "AOUT", "U1", "GPIO32", "MOISTURE") in edges
    assert ("R1", "1", "U1", "GPIO4", "PUMP_CTRL") in edges  # GPIO → 220 Ω
    assert ("R1", "2", "Q1", "G", "GATE") in edges  # 220 Ω → gate
    assert ("R2", "1", "Q1", "G", "GATE") in edges  # 10 kΩ pull-down from gate …
    assert ("R2", "2", "U1", "GND", "GND") in edges  # … to ground
    assert ("Q1", "S", "U1", "GND", "GND") in edges
    assert ("S1", "VCC", "U1", "3V3", "VCC_LOGIC") in edges  # @VLOGIC on a 3.3 V controller
    assert ("PS1", "GND", "U1", "GND", "GND") in edges  # common ground
    assert ("Q1", "D", "M1", "-", "PUMP_NEG") in edges
    assert ("M1", "+", "PS1", "V+", "PUMP_POS") in edges
    assert ("D1", "Cathode", "M1", "+", "PUMP_POS") in edges  # band to pump +
    assert ("D1", "Anode", "M1", "-", "PUMP_NEG") in edges


def test_rails_resolve_on_uno():
    _, _, _, conns = _build("water_level_alarm", controller="arduino_uno")
    edges = _edges(conns)
    assert ("US1", "VCC", "U1", "+5V", "VCC_5V") in edges
    assert ("US1", "GND", "U1", "GND", "GND") in edges


def test_echo_divider_only_on_3v3_controller():
    _, _, uno_pins, uno = _build("water_level_alarm", controller="arduino_uno")
    assert ("US1", "ECHO", "U1", uno_pins["ECHO"], "ECHO") in _edges(uno)
    assert not any(c.from_ref == "RD1" or c.to_ref == "RD1" for c in uno)

    _, _, esp_pins, esp = _build("water_level_alarm", controller="esp32")
    edges = _edges(esp)
    assert ("US1", "ECHO", "RD1", "TOP", "ECHO_5V") in edges
    assert ("RD1", "MID", "U1", esp_pins["ECHO"], "ECHO") in edges
    assert not any(c.from_ref == "US1" and c.from_pin == "ECHO" and c.to_ref == "U1" for c in esp)


def test_every_signal_net_gets_a_distinct_pin():
    _, _, pin_map, _ = _build("water_level_alarm", controller="esp32")
    assert set(pin_map) == {"ECHO", "TRIG", "BUZZER", "LED"}
    assert len(set(pin_map.values())) == 4


@pytest.mark.parametrize("project_type,req", [
    ("irrigation", {"wifi": True, "controller": "esp32"}),
    ("water_level_alarm", {"controller": "esp32"}),
    ("water_level_alarm", {"controller": "arduino_uno"}),
    ("motion_light", {}),
])
def test_shipped_templates_fully_resolve_against_catalogue(project_type, req):
    _, parts, _, conns = _build(project_type, **req)
    assert unknown_pins(conns, parts, CAT) == []
    assert not any(c.from_pin.startswith("@") or c.to_pin.startswith("@") for c in conns)


def test_unknown_pins_reported_not_invented():
    template, parts, pin_map, _ = _build("irrigation", wifi=True, controller="esp32")
    stripped = Catalogue([
        c if c.id not in ("esp32_devkit_v1", "pump_mini_5v")
        else c.model_copy(update={"pins": [p for p in c.pins if p.name not in ("GND", "+")]})
        for c in CAT.all()
    ])
    conns = build_circuit(template, parts, pin_map, stripped)
    problems = unknown_pins(conns, parts, stripped)
    assert "U1.@GND: esp32_devkit_v1 has no rail @GND in components.json" in problems
    assert "M1.+: pump_mini_5v has no pin '+' in components.json" in problems
    assert not any(p.startswith(("Q1.", "D1.", "S1.")) for p in problems)


def test_motion_light_pins_on_pir_exist():
    _, parts, _, conns = _build("motion_light")
    assert not any(p.startswith("PIR1.") for p in unknown_pins(conns, parts, CAT))


def test_missing_pin_map_entry_raises():
    template, parts, pin_map, _ = _build("motion_light")
    with pytest.raises(CircuitError, match="MOTION"):
        build_circuit(template, parts, {k: v for k, v in pin_map.items() if k != "MOTION"}, CAT)


def test_missing_required_role_raises():
    template, parts, pin_map, _ = _build("motion_light")
    with pytest.raises(CircuitError, match="led"):
        build_circuit(template, [p for p in parts if p.role != "led"], pin_map, CAT)
