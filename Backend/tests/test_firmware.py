import re
import subprocess
from types import SimpleNamespace

import pytest

from Backend.app import firmware
from Backend.app.catalogue import load_catalogue
from Backend.app.circuit import pin_needs
from Backend.app.firmware import FirmwareError, arduino_pin, compile_check, render_firmware
from Backend.app.pins import assign_pins
from Backend.app.projects import load_template
from Backend.app.schemas import Requirements
from Backend.app.selector import select_parts

CASES = {
    "irrigation.ino.j2": ({"MOISTURE": "GPIO32", "PUMP_CTRL": "GPIO4"},
                          {"DRY_THRESHOLD": 2500, "WET_THRESHOLD": 1800, "PUMP_MAX_ON_MS": 10000}),
    "water_level_alarm.ino.j2": ({"TRIG": "GPIO13", "ECHO": "GPIO4", "BUZZER": "GPIO14", "LED": "GPIO25"},
                                 {"EMPTY_CM": 80, "MEASURE_INTERVAL_MS": 500}),
    "motion_light.ino.j2": ({"MOTION": "GPIO4", "LIGHT": "GPIO13"}, {"HOLD_SECONDS": 30}),
}


def loop_body(code: str) -> str:
    start = code.index("void loop() {")
    depth, i = 0, code.index("{", start)
    for j in range(i, len(code)):
        depth += {"{": 1, "}": -1}.get(code[j], 0)
        if depth == 0:
            return code[i:j]
    raise AssertionError("unbalanced loop()")


@pytest.mark.parametrize("template", CASES)
@pytest.mark.parametrize("wifi", [True, False])
def test_templates_render_with_assigned_pins(template, wifi):
    pins, params = CASES[template]
    files = render_firmware(template, pins, params, wifi=wifi, board="esp32")
    code = files["sketch.ino"]
    assert set(files) == {"sketch.ino", "README.md"}
    assert "{{" not in code and "{%" not in code and "}}" not in code
    for pin in pins.values():
        assert re.search(rf"#define \w+_PIN {pin.removeprefix('GPIO')}\b", code), pin
    assert ("#include <WebServer.h>" in code) is wifi
    assert ("server.handleClient()" in loop_body(code)) is wifi
    assert code.lstrip().startswith("/*") and "Pins:" in code.split("*/")[0]  # header lists pins


@pytest.mark.parametrize("template", CASES)
def test_no_long_blocking_delay_in_loop(template):
    pins, params = CASES[template]
    body = loop_body(render_firmware(template, pins, params, wifi=True, board="esp32")["sketch.ino"])
    assert not [int(ms) for ms in re.findall(r"\bdelay\((\d+)\)", body) if int(ms) > 100]
    assert "millis()" in body


def test_irrigation_logic_and_params():
    pins, params = CASES["irrigation.ino.j2"]
    code = render_firmware("irrigation.ino.j2", pins, params, wifi=False, board="esp32")["sketch.ino"]
    assert "const int DRY_THRESHOLD = 2500;" in code and "const int WET_THRESHOLD = 1800;" in code
    assert "moisture > DRY_THRESHOLD" in code and "moisture < WET_THRESHOLD" in code  # dry reads higher
    assert "const int SAMPLES = 10;" in code and "LOCKOUT_MS = 60000" in code and "PUMP_MAX_ON_MS" in code
    assert "STATUS_EVERY_MS = 2000" in code


def test_water_level_uses_timeout_and_empty_threshold():
    pins, params = CASES["water_level_alarm.ino.j2"]
    code = render_firmware("water_level_alarm.ino.j2", pins, params, wifi=False, board="esp32")["sketch.ino"]
    assert "pulseIn(ECHO_PIN, HIGH, ECHO_TIMEOUT_US)" in code and "distanceCm > EMPTY_CM" in code


def test_motion_light_hold_time():
    pins, params = CASES["motion_light.ino.j2"]
    code = render_firmware("motion_light.ino.j2", pins, params, wifi=False, board="esp32")["sketch.ino"]
    assert "HOLD_MS = 30 * 1000UL" in code and "now - lastMotionAt >= HOLD_MS" in code


def test_uno_pins_and_threshold_scaling():
    files = render_firmware("irrigation.ino.j2", {"MOISTURE": "A0", "PUMP_CTRL": "D3"},
                            CASES["irrigation.ino.j2"][1], wifi=False, board="arduino_uno_r3")
    code = files["sketch.ino"]
    assert "#define MOISTURE_PIN A0" in code and "#define PUMP_PIN 3" in code
    assert "DRY_THRESHOLD = 625;" in code and "WET_THRESHOLD = 450;" in code  # 12-bit → 10-bit
    assert "0–1023" in code and "Arduino Uno R3" in code


def test_readme_lists_pins_thresholds_and_calibration():
    pins, params = CASES["irrigation.ino.j2"]
    readme = render_firmware("irrigation.ino.j2", pins, params, wifi=True, board="esp32")["README.md"]
    assert "| MOISTURE | GPIO32 | `32` |" in readme and "| PUMP_CTRL | GPIO4 | `4` |" in readme
    assert "| `DRY_THRESHOLD` | 2500 |" in readme
    assert "Serial Monitor" in readme and "dry" in readme and "wet" in readme
    assert "YOUR_WIFI_SSID" in readme and "esp32:esp32:esp32doit-devkit-v1" in readme


def test_errors():
    pins, params = CASES["irrigation.ino.j2"]
    with pytest.raises(FirmwareError, match="PUMP_CTRL"):
        render_firmware("irrigation.ino.j2", {"MOISTURE": "GPIO32"}, params, wifi=False, board="esp32")
    with pytest.raises(FirmwareError, match="ESP32"):
        render_firmware("irrigation.ino.j2", pins, params, wifi=True, board="arduino_uno")
    with pytest.raises(FirmwareError, match="unsupported board"):
        render_firmware("irrigation.ino.j2", pins, params, wifi=False, board="stm32")
    with pytest.raises(FirmwareError):
        render_firmware("nope.ino.j2", pins, params, wifi=False, board="esp32")


def test_arduino_pin():
    assert [arduino_pin(p) for p in ("GPIO32", "GPIO4", "D2", "A0")] == ["32", "4", "2", "A0"]
    with pytest.raises(FirmwareError):
        arduino_pin("3V3")


@pytest.mark.parametrize("project_type,req", [
    ("irrigation", {"wifi": True, "controller": "esp32"}),
    ("water_level_alarm", {"controller": "arduino_uno"}),
    ("motion_light", {}),
])
def test_day3_pipeline_output_renders(project_type, req):
    """Template params and pin nets from the YAML + Day 3 pipeline fit the firmware templates."""
    cat = load_catalogue()
    template = load_template(project_type)
    requirements = Requirements(project_type=project_type, **{"wifi": False, **req})
    parts = select_parts(requirements, template, cat, cite=False)
    controller = cat.get(parts[0].component_id)
    pin_map = assign_pins(controller, pin_needs(template, parts, controller), requirements.wifi)
    files = render_firmware(template.firmware_template, pin_map, template.firmware_params,
                            wifi=requirements.wifi, board=controller.id)
    assert "{{" not in files["sketch.ino"]


# ── compile_check ────────────────────────────────────────────────────────────
def test_compile_check_without_cli_never_claims_success(monkeypatch):
    monkeypatch.setattr(firmware.shutil, "which", lambda name: None)
    result = compile_check({"sketch.ino": "void setup(){} void loop(){}"}, "arduino:avr:uno")
    assert result["compiled"] is None and "not tested" in result["log"]


@pytest.mark.parametrize("returncode,expected", [(0, True), (1, False)])
def test_compile_check_with_cli(monkeypatch, returncode, expected):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["files"] = sorted(p.name for p in __import__("pathlib").Path(cmd[-1]).iterdir())
        return SimpleNamespace(returncode=returncode, stdout="out", stderr="err")

    monkeypatch.setattr(firmware.shutil, "which", lambda name: "/usr/bin/arduino-cli")
    monkeypatch.setattr(firmware.subprocess, "run", fake_run)
    result = compile_check({"sketch.ino": "x", "README.md": "y"}, "arduino:avr:uno")
    assert result == {"compiled": expected, "log": "out\nerr"}
    assert seen["cmd"][1:4] == ["compile", "--fqbn", "arduino:avr:uno"] and seen["files"] == ["README.md", "sketch.ino"]


def test_compile_check_timeout(monkeypatch):
    def slow(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(firmware.shutil, "which", lambda name: "/usr/bin/arduino-cli")
    monkeypatch.setattr(firmware.subprocess, "run", slow)
    assert compile_check({"sketch.ino": "x"}, "arduino:avr:uno")["compiled"] is False
