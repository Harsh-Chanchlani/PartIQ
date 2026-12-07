import pytest

from Backend.app.catalogue import load_catalogue
from Backend.app.projects import ProjectTemplate, TemplateError, get_template, load_template, parse_optional_if

TYPES = ["irrigation", "water_level_alarm", "motion_light"]
CAT = load_catalogue()
CATEGORIES = {c.category for c in CAT.all()}


@pytest.mark.parametrize("project_type", TYPES)
def test_shipped_templates_valid_against_catalogue(project_type):
    t = load_template(project_type)
    assert t.project_type == project_type and t.firmware_template.endswith(".ino.j2")
    for name, role in t.roles.items():
        assert role.category in CATEGORIES, f"{name}: {role.category} not in catalogue"
        if role.component:
            assert CAT.get(role.component).category == role.category


def test_irrigation_template_shape():
    t = get_template("irrigation")
    assert t.roles["driver"].category == "mosfet" and t.roles["driver"].drives == "pump"
    assert t.roles["flyback"].optional_if == "driver_has_flyback"
    assert t.firmware_params == {"DRY_THRESHOLD": 2500, "WET_THRESHOLD": 1800, "PUMP_MAX_ON_MS": 10000}
    first = t.connections[2]
    assert (str(first.a), str(first.b), first.net) == ("moisture_sensor.AOUT", "controller.@ADC", "MOISTURE")


def test_conditional_connections_parsed():
    t = get_template("water_level_alarm")
    assert t.roles["echo_divider"].when == "logic_3v3"
    assert {c.when for c in t.connections if c.net.startswith("ECHO")} == {"logic_3v3", "logic_5v"}


def test_parse_optional_if():
    assert parse_optional_if("driver_has_flyback") == ("driver", "has_flyback")
    assert parse_optional_if("gate_driver_has_flyback") == ("gate_driver", "has_flyback")
    with pytest.raises(ValueError):
        parse_optional_if("whenever")


BASE = {
    "name": "t", "project_type": "motion_light", "firmware_template": "x.ino.j2",
    "roles": {"controller": {"category": "microcontroller", "ref": "U1"}, "led": {"category": "led", "ref": "LED1"}},
}


def _tpl(**changes):
    return ProjectTemplate.model_validate({**BASE, "connections": [["led.A", "controller.@DOUT", "LIGHT"]], **changes})


def test_model_accepts_minimal():
    assert _tpl().connections[0].b.pin == "@DOUT"


@pytest.mark.parametrize("connections", [
    [["ghost.A", "controller.@DOUT", "X"]],          # unknown role
    [["led.@DOUT", "controller.GND", "X"]],          # token on a non-controller role
    [["led.A", "controller.@SPI", "X"]],             # unknown token (@PWM is valid since NextGen)
    [["led.A", "controller.@DOUT", "lower"]],        # bad net name
    [["led.A", "controller.@DOUT"]],                 # too short
    [["ledA", "controller.@DOUT", "X"]],             # not role.PIN
    [["led.A", "controller.@DOUT", "X"], ["led.C", "controller.@DIN", "X"]],  # one net, two kinds
])
def test_model_rejects_bad_connections(connections):
    with pytest.raises(ValueError):
        _tpl(connections=connections)


def test_model_rejects_bad_roles():
    with pytest.raises(ValueError, match="controller"):
        _tpl(roles={"led": {"category": "led", "ref": "LED1"}})
    with pytest.raises(ValueError, match="duplicate refs"):
        _tpl(roles={**BASE["roles"], "led2": {"category": "led", "ref": "LED1"}})
    with pytest.raises(ValueError, match="drives"):
        _tpl(roles={**BASE["roles"], "q": {"category": "mosfet", "ref": "Q1", "drives": "pump"}})


def test_load_errors(tmp_path):
    with pytest.raises(TemplateError, match="No template"):
        load_template("rocket", tmp_path)
    (tmp_path / "bad.yaml").write_text("roles: [unclosed", encoding="utf-8")
    with pytest.raises(TemplateError, match="YAML"):
        load_template("bad", tmp_path)
    (tmp_path / "irrigation.yaml").write_text("name: x\nroles: {}\nconnections: []\nfirmware_template: a\n", encoding="utf-8")
    with pytest.raises(TemplateError):
        load_template("irrigation", tmp_path)
