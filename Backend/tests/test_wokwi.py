import json
import re

import pytest

from Backend.app.catalogue import load_catalogue
from Backend.app.circuit import build_circuit, pin_needs
from Backend.app.config import get_settings
from Backend.app.firmware import render_firmware
from Backend.app.pins import assign_pins
from Backend.app.projects import load_template
from Backend.app.schemas import Requirements
from Backend.app.selector import select_parts
from Backend.app.wokwi import DISCLAIMER, WokwiError, build_wokwi_diagram, load_wokwi_map, wokwi_pin

CAT = load_catalogue()
MANUAL = json.loads((get_settings().data_dir / "raw" / "wokwi_irrigation_manual.json").read_text())


def _project(project_type, pin_map=None, **req):
    template = load_template(project_type)
    requirements = Requirements(project_type=project_type, **{"wifi": False, **req})
    parts = select_parts(requirements, template, CAT, cite=False)
    controller = CAT.get(parts[0].component_id)
    pin_map = pin_map or assign_pins(controller, pin_needs(template, parts, controller), requirements.wifi)
    circuit = build_circuit(template, parts, pin_map, CAT)
    diagram, notes = build_wokwi_diagram(parts, circuit, controller.id, CAT)
    return template, parts, controller, pin_map, diagram, notes


def _pairs(connections):
    return {frozenset(c[:2]) for c in connections}


CASES = [
    ("irrigation", {"wifi": True, "controller": "esp32"}),
    ("water_level_alarm", {"controller": "esp32"}),
    ("water_level_alarm", {"controller": "arduino_uno"}),
    ("motion_light", {}),
]


# ── matches the hand-verified diagram ────────────────────────────────────────
def test_irrigation_matches_manual_diagram():
    """Same pins as the manual file (pump on GPIO23) → identical connections, ids, types and attrs."""
    *_, diagram, _ = _project("irrigation", {"MOISTURE": "GPIO32", "PUMP_CTRL": "GPIO23"}, wifi=True, controller="esp32")
    assert _pairs(diagram["connections"]) == _pairs(MANUAL["connections"])
    simplify = lambda ps: sorted((p["id"], p["type"], json.dumps(p.get("attrs", {}), sort_keys=True)) for p in ps)  # noqa: E731
    assert simplify(diagram["parts"]) == simplify(MANUAL["parts"])
    assert {k: diagram[k] for k in ("version", "author", "editor", "dependencies")} == \
           {k: MANUAL[k] for k in ("version", "author", "editor", "dependencies")}


@pytest.mark.parametrize("project_type,req", CASES)
def test_diagram_pins_match_firmware_defines(project_type, req):
    """Every controller GPIO in diagram.json is a #define in sketch.ino, and vice versa."""
    template, parts, controller, pin_map, diagram, _ = _project(project_type, **req)
    sketch = render_firmware(template.firmware_template, pin_map, template.firmware_params,
                             req.get("wifi", False), controller.id)["sketch.ino"]
    defined = set(re.findall(r"#define \w+_PIN (\w+)", sketch))
    board_id = diagram["parts"][0]["id"]
    used = set()
    for a, b, *_ in diagram["connections"]:
        for end in (a, b):
            ref, pin = end.split(":", 1)
            if ref == board_id and re.fullmatch(r"A?\d+", pin):
                used.add(pin)
    assert used == defined


@pytest.mark.parametrize("project_type,req", CASES)
def test_diagram_shape_and_known_pins(project_type, req):
    *_, diagram, notes = _project(project_type, **req)
    assert diagram["version"] == 1 and diagram["parts"][0]["left"] == 0  # board first, at the left
    assert all(p["left"] > 0 for p in diagram["parts"][1:])  # others in a column to the right
    ids = {p["id"] for p in diagram["parts"]} | {"$serialMonitor"}
    for a, b, colour, waypoints in diagram["connections"]:
        assert a.split(":")[0] in ids and b.split(":")[0] in ids and isinstance(waypoints, list)
    assert notes[0] == DISCLAIMER
    assert not any("not confirmed" in n for n in notes)  # every mapped pin has a confirmed Wokwi name


def test_esp32_serial_monitor_always_present():
    for project_type, req in CASES:
        *_, controller, _, diagram, _ = _project(project_type, **req)
        pairs = _pairs(diagram["connections"])
        if controller.id.startswith("esp32"):
            assert frozenset({"esp:TX", "$serialMonitor:RX"}) in pairs
            assert frozenset({"esp:RX", "$serialMonitor:TX"}) in pairs


def test_water_level_esp32_shorts_divider_and_uses_5v():
    *_, pin_map, diagram, notes = _project("water_level_alarm", controller="esp32")
    pairs = _pairs(diagram["connections"])
    echo = pin_map["ECHO"].removeprefix("GPIO")
    assert frozenset({"sonar1:ECHO", f"esp:{echo}"}) in pairs  # divider replaced by a wire
    assert frozenset({"sonar1:VCC", "esp:5V"}) in pairs
    assert frozenset({"bz1:2", f"esp:{pin_map['BUZZER'].removeprefix('GPIO')}"}) in pairs  # buzzer + is pin 2
    assert any("Divider not simulated" in n for n in notes)
    assert any("SUBSTITUTE" in n and "buzzer" in n.lower() for n in notes)


def test_grounds_spread_over_board_gnd_pins():
    *_, diagram, _ = _project("water_level_alarm", controller="esp32")
    grounds = [b for a, b, *_ in diagram["connections"] if b.startswith("esp:GND")]
    assert len(grounds) == 3 and set(grounds) == {"esp:GND.1", "esp:GND.2", "esp:GND.3"}


def test_uno_diagram():
    *_, pin_map, diagram, _ = _project("water_level_alarm", controller="arduino_uno")
    assert diagram["parts"][0] == {"type": "wokwi-arduino-uno", "id": "uno", "top": 0, "left": 0, "attrs": {}}
    pairs = _pairs(diagram["connections"])
    assert frozenset({"sonar1:ECHO", f"uno:{pin_map['ECHO'].removeprefix('D')}"}) in pairs
    assert frozenset({"sonar1:VCC", "uno:5V"}) in pairs
    assert not any("$serialMonitor" in c[1] for c in diagram["connections"])  # Uno serial attaches itself


def test_notes_name_every_substitute_and_never_claim_full_simulation():
    *_, notes = _project("irrigation", wifi=True, controller="esp32")
    text = "\n".join(notes)
    assert "S1" in text and "M1" in text and text.count("SUBSTITUTE") == 2
    for ref in ("Q1", "R2", "D1", "PS1"):
        assert any(n.startswith(ref) for n in notes)
    assert "not a full simulation" in text and "full simulation of the real" not in text.replace("not a full", "")


def test_unknown_pin_left_unconnected_with_note():
    wmap = json.loads(json.dumps(load_wokwi_map()))
    del wmap["soil_cap_v12"]["pin_map"]["AOUT"]
    template, parts, controller, pin_map, *_ = _project("irrigation", wifi=True, controller="esp32")
    diagram, notes = build_wokwi_diagram(parts, build_circuit(template, parts, pin_map, CAT), controller.id, CAT, wmap)
    assert not any("pot1:SIG" in c[:2] for c in diagram["connections"])
    assert "S1.AOUT: Wokwi pin name not confirmed, left unconnected" in notes


def test_controller_without_mapping_raises():
    template, parts, controller, pin_map, *_ = _project("motion_light")
    wmap = {k: v for k, v in load_wokwi_map().items() if k != controller.id}
    with pytest.raises(WokwiError):
        build_wokwi_diagram(parts, build_circuit(template, parts, pin_map, CAT), controller.id, CAT, wmap)


def test_wokwi_pin():
    esp = load_wokwi_map()["esp32_devkit_v1"]
    uno = load_wokwi_map()["arduino_uno_r3"]
    assert [wokwi_pin(esp, p) for p in ("GPIO32", "3V3", "GND", "VIN", "EN")] == ["32", "3V3", "GND.1", "5V", None]
    assert [wokwi_pin(uno, p) for p in ("D2", "A0", "+5V", "GND")] == ["2", "A0", "5V", "GND.1"]
