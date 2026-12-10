"""Architecture views (block diagram, power tree, pin map): deterministic builders, artifact chain and API."""

import random

import pytest
from fastapi.testclient import TestClient

from Backend.app import citations
from Backend.app.architecture import build_views, project_of
from Backend.app.architecture import pin_view as pin_view_module
from Backend.app.architecture.block_diagram import COLUMN_X
from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.config import Settings
from Backend.app.llm import LLMClient, get_llm
from Backend.app.main import app
from Backend.app.pins import PinCapabilities
from Backend.app.pipeline import generate
from Backend.app.project.api import get_service
from Backend.app.project.artifacts import ARCHITECTURE
from Backend.app.schemas import CheckResult, Connection, Requirements, SelectedPart, Spec
from Backend.tests.project_support import FixtureLLM, make_service


def _llm() -> LLMClient:
    return LLMClient(Settings(llm_mode="mock"))


def _template(project_type="irrigation", controller="esp32", wifi=True):
    result = generate(Requirements(project_type=project_type, controller=controller, wifi=wifi, power="adapter"),
                      _llm(), cite=False)
    return result, build_views(result.parts, result.wiring, result.checks, default_catalogue(), wifi)


def _part(ref, component_id, role=None, provenance=None):
    return SelectedPart(role=role or ref.lower(), component_id=component_id, ref=ref, reason="test",
                        provenance=provenance)


def _wire(a, b, net):
    (fr, fp), (tr, tp) = a.split("."), b.split(".", 1)
    return Connection(from_ref=fr, from_pin=fp, to_ref=tr, to_pin=tp, net=net)


def _spec(value, unit=None):
    return Spec(value=value, unit=unit, source_field="test fixture", source_file="fixture.pdf", source_page=1)


def _catalogue(**extra_specs) -> Catalogue:
    """The live catalogue with extra (fixture) specs on some parts: {component_id: {field: Spec}}."""
    components = []
    for c in default_catalogue().all():
        if c.id in extra_specs:
            c = c.model_copy(update={"specs": {**c.specs, **extra_specs[c.id]}})
        components.append(c)
    return Catalogue(components)


def _node(view, ref):
    return next(n for n in view["block_diagram"]["nodes"] if n["id"] == ref)


def _edge(view, source, target, kind=None):
    return next(e for e in view["block_diagram"]["edges"]
                if e["source"] == source and e["target"] == target and (kind is None or e["kind"] == kind))


# ── block diagram ────────────────────────────────────────────────────────────
def test_block_diagram_columns_and_passive_badges():
    _, views = _template("irrigation")
    columns = {n["id"]: n["column"] for n in views["block_diagram"]["nodes"]}
    assert columns == {"S1": "input", "U1": "controller", "Q1": "driver", "M1": "output", "PS1": "power"}
    # resistors and the flyback diode are badges on the edges they belong to, not nodes
    assert [b["ref"] for b in _edge(views, "U1", "Q1")["badges"]] == ["R1", "R2"]
    assert [b["ref"] for b in _edge(views, "Q1", "M1", "switched")["badges"]] == ["D1"]


def test_driver_sits_between_controller_and_its_load():
    _, views = _template("irrigation")
    u1, q1, m1 = (_node(views, r)["position"] for r in ("U1", "Q1", "M1"))
    assert u1["x"] < q1["x"] < m1["x"]
    assert q1["y"] == m1["y"]  # on the row of the load it switches
    assert _node(views, "PS1")["position"]["y"] < min(u1["y"], q1["y"], m1["y"])  # power source on top


def test_signal_types_from_pin_kinds_and_interfaces():
    _, views = _template("irrigation")
    assert _edge(views, "S1", "U1")["kind"] == "analog"  # AOUT is an analog_out pin
    assert _edge(views, "U1", "Q1")["kind"] == "digital"
    assert _edge(views, "PS1", "M1")["kind"] == "power"
    assert _edge(views, "U1", "S1", "power")["label"] == "3.3 V"

    parts = [_part("U1", "esp32_devkit_v1", "controller"), _part("E1", "bme280_module"),
             _part("T1", "ds18b20_probe"), _part("SV1", "sg90_servo"), _part("BB1", "breadboard_830")]
    circuit = [_wire("E1.SDA", "U1.GPIO21", "SDA"), _wire("E1.SCL", "U1.GPIO22", "SCL"),
               _wire("E1.VCC", "U1.3V3", "VCC_3V3"), _wire("T1.DQ", "U1.GPIO4", "T1"),
               _wire("SV1.SIG", "U1.GPIO18", "SV1")]
    view = build_views(parts, circuit, [], default_catalogue(), False)
    assert _edge(view, "E1", "U1")["kind"] == "I2C" and sorted(_edge(view, "E1", "U1")["nets"]) == ["SCL", "SDA"]
    assert _edge(view, "T1", "U1")["kind"] == "1-Wire"
    assert _edge(view, "U1", "SV1")["kind"] == "PWM"
    # breadboard omitted from the drawing, listed as build material
    assert "BB1" not in {n["id"] for n in view["block_diagram"]["nodes"]}
    assert [b["ref"] for b in view["block_diagram"]["build_materials"]] == ["BB1"]


def test_block_diagram_positions_are_deterministic():
    result, views = _template("water_level_alarm", "esp32", False)
    again = build_views(result.parts, result.wiring, result.checks, default_catalogue(), False)
    assert again == views
    shuffled_parts, shuffled_wires = list(result.parts), list(result.wiring)
    random.Random(7).shuffle(shuffled_parts)
    random.Random(7).shuffle(shuffled_wires)
    shuffled = build_views(shuffled_parts, shuffled_wires, result.checks, default_catalogue(), False)
    positions = lambda v: {n["id"]: n["position"] for n in v["block_diagram"]["nodes"]}  # noqa: E731
    assert positions(shuffled) == positions(views)
    assert {n["position"]["x"] for n in views["block_diagram"]["nodes"]} <= set(COLUMN_X.values())


def test_voltage_domains_status_badges_and_ai_suggested():
    parts = [_part("U1", "arduino_uno_r3", "controller"), _part("S1", "pir_hc_sr501", provenance="VERIFIED"),
             _part("Q1", "npn_2n2222", provenance="AI_SUGGESTED")]
    circuit = [_wire("S1.VCC", "U1.+5V", "VCC_5V"), _wire("S1.OUT", "U1.D2", "MOTION"),
               Connection(from_ref="Q1", from_pin="?", to_ref="U1", to_pin="?", net="Q1", unresolved=True,
                          reason="pin not in the catalogue")]
    checks = [CheckResult(rule_id="R13_unresolved_connections", status="WARN", components=["Q1", "U1"], message="x"),
              CheckResult(rule_id="R13_unresolved_connections", status="WARN", components=["Q1", "U1"], message="y")]
    view = build_views(parts, circuit, checks, default_catalogue(), False,
                       [{"ref": "X1", "generic_name": "IP65 box", "function": "Enclosure"}])
    assert _node(view, "U1")["domain"]["label"] == "5 V" and _node(view, "S1")["domain"]["key"] == "5v"
    assert _node(view, "Q1")["domain"]["label"] == "V unknown"
    assert _node(view, "Q1")["ai_suggested"] and not _node(view, "S1")["ai_suggested"]
    assert _node(view, "U1")["status"] == [{"rule_id": "R13_unresolved_connections", "status": "WARN",
                                             "message": "x; y"}]  # one badge per rule
    assert _edge(view, "U1", "Q1")["kind"] == "unresolved"
    x1 = _node(view, "X1")
    assert x1["off_catalogue"] and x1["ai_suggested"] and x1["column"] == "off_catalogue"


# ── power tree ───────────────────────────────────────────────────────────────
def test_power_tree_groups_rails_and_propagates_unknown():
    _, views = _template("irrigation")
    power = views["power_tree"]
    rails = {r["id"]: r for r in power["rails"]}
    assert set(rails) == {"PS1.V+", "U1.3V3"}
    assert [c["ref"] for c in rails["PS1.V+"]["consumers"]] == ["M1"]
    assert [c["ref"] for c in rails["U1.3V3"]["consumers"]] == ["S1"]
    pump = rails["PS1.V+"]["consumers"][0]
    assert pump["current"] is None and pump["unknown"] == "UNKNOWN — missing rated_current_ma for pump_mini_5v"
    assert rails["PS1.V+"]["budget"] == {"known_ma": 0.0, "partial": True, "capacity_ma": None, "over": False,
                                         "unknown": ["UNKNOWN — missing rated_current_ma for pump_mini_5v"]}
    assert rails["PS1.V+"]["capacity_unknown"] == "UNKNOWN — missing max_current_a for psu_5v_2a"
    assert pump["r01"]["rule_id"] == "R01_supply_voltage" and pump["r01"]["status"] == "UNKNOWN"
    # the ESP32 is not fed by the pump supply: USB / external root with its onboard regulator
    assert [t["type"] for t in power["tree"]] == ["supply", "external"]
    assert power["tree"][1]["children"][0]["ref"] == "U1"
    assert {r["rule_id"] for r in power["review"]} >= {"R09_power_budget"}
    assert all(r["rule_id"] == "R09_power_budget" for r in power["r09"])


def test_partial_budget_with_known_and_unknown_consumers():
    parts = [_part("U1", "esp32_devkit_v1", "controller"), _part("T1", "ds18b20_probe"), _part("S1", "soil_cap_v12")]
    circuit = [_wire("T1.VDD", "U1.3V3", "VCC_3V3"), _wire("S1.VCC", "U1.3V3", "VCC_3V3"),
               _wire("T1.GND", "U1.GND", "GND"), _wire("S1.GND", "U1.GND", "GND")]
    rail = build_views(parts, circuit, [], default_catalogue(), False)["power_tree"]["rails"][0]
    probe = next(c for c in rail["consumers"] if c["ref"] == "T1")
    assert probe["current"]["ma"] == 1.5 and probe["current"]["field"] == "current_max_ma"
    assert probe["current"]["source_page"] == 2
    assert rail["budget"]["known_ma"] == 1.5 and rail["budget"]["partial"] is True
    assert rail["budget"]["unknown"] == ["UNKNOWN — missing rated_current_ma for soil_cap_v12"]


def _battery_on_uno_5v(catalogue):
    parts = [_part("U1", "arduino_uno_r3", "controller"), _part("BT1", "batt_4aa", "power"),
             _part("S1", "pir_hc_sr501")]
    circuit = [_wire("BT1.+", "U1.+5V", "VBAT"), _wire("BT1.-", "U1.GND", "GND"),
               _wire("S1.VCC", "U1.+5V", "VBAT"), _wire("S1.GND", "U1.GND", "GND")]
    return build_views(parts, circuit, [], catalogue, False)["power_tree"]


def test_battery_into_uno_5v_pin_is_flagged():
    # fixture: 4×AA with fresh-cell maximum 6.4 V (the live catalogue has no battery voltage spec)
    power = _battery_on_uno_5v(_catalogue(batt_4aa={"voltage_max": _spec(6.4, "V")}))
    flag = power["flags"][0]
    assert flag["rule_id"] == "PWR_rail_pin_feed" and flag["status"] == "FAIL"
    assert "6.4 V exceeds 5.5 V" in flag["message"] and flag["refs"] == ["BT1", "U1"]
    regulator = power["tree"][0]["children"][0]["children"][0]
    assert regulator["ref"] == "U1" and regulator["bypassed"] is True
    assert any(r["rule_id"] == "PWR_rail_pin_feed" and r["status"] == "FAIL" for r in power["review"])
    # without the battery's voltage in the catalogue the flag stays, as UNKNOWN (never a guessed pass)
    unknown = _battery_on_uno_5v(default_catalogue())["flags"][0]
    assert unknown["status"] == "UNKNOWN" and "missing voltage_max for batt_4aa" in unknown["message"]


def test_battery_life_only_when_everything_is_known():
    parts = [_part("U1", "esp32_devkit_v1", "controller"), _part("BT1", "batt_4aa", "power"),
             _part("T1", "ds18b20_probe")]
    circuit = [_wire("BT1.+", "T1.VDD", "VBAT"), _wire("BT1.-", "T1.GND", "GND")]
    life = build_views(parts, circuit, [], default_catalogue(), False)["power_tree"]["battery_life"][0]
    assert life["possible"] is False and "missing capacity_mah for batt_4aa" in life["message"]
    catalogue = _catalogue(batt_4aa={"capacity_mah": _spec(2000, "mAh")})
    life = build_views(parts, circuit, [], catalogue, False)["power_tree"]["battery_life"][0]
    assert life["possible"] is True and life["total_ma"] == 1.5 and life["hours"] == pytest.approx(1333.33)
    assert life["formula"].startswith("2000 mAh ÷ 1.5 mA")


# ── pin map ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("wifi", [True, False])
def test_pin_classification_matches_the_pin_assigner(wifi):
    result, views = _template("irrigation", "esp32", wifi)
    pins = {p["name"]: p for p in views["pin_view"]["pins"]}
    caps = PinCapabilities(default_catalogue().get("esp32_devkit_v1"))
    by_code = lambda code: {n for n, p in pins.items() if any(r["code"] == code for r in p["restrictions"])}  # noqa
    assert by_code("forbidden") == caps.forbidden == {f"GPIO{i}" for i in range(6, 12)}
    assert by_code("strapping") == caps.strapping
    assert by_code("input_only") == caps.input_only
    assert by_code("adc2_wifi") == (caps.adc2 if wifi else set())
    assert pins["GPIO6"]["restrictions"][0]["table"] == "forbidden_pins"


def test_every_used_pin_appears_exactly_once():
    for args in (("irrigation", "esp32", True), ("water_level_alarm", "esp32", False),
                 ("motion_light", "arduino_uno", False)):
        result, views = _template(*args)
        pv = views["pin_view"]
        names = [p["name"] for p in pv["pins"]]
        assert len(names) == len(set(names))
        controller = next(p.ref for p in result.parts if p.role == "controller")
        wired = {pin for c in result.wiring if not c.unresolved
                 for ref, pin in ((c.from_ref, c.from_pin), (c.to_ref, c.to_pin)) if ref == controller}
        assert {p["name"] for p in pv["pins"] if p["used"]} == wired
        assert {r["pin"] for r in pv["rows"]} == wired  # side table covers the same pins


def test_uno_layout_labels_and_forbidden_serial_pins():
    _, views = _template("motion_light", "arduino_uno", False)
    pv = views["pin_view"]
    pins = {p["name"]: p for p in pv["pins"]}
    assert pv["board"]["generic"] is False and pv["board"]["verified"] is False
    assert {n for n, p in pins.items() if p["restricted"]} == {"D0", "D1"}
    assert pins["A4"]["labels"] == ["SDA", "A4"]  # the R3 SDA header pin is the same signal as A4
    assert pins["D1"]["labels"] == ["TX→1"]
    led = next(r for r in pv["rows"] if r["ref"] == "R1")
    assert led["through"] == ["LED1.A"]  # a series resistor shows the part on its other side


def test_generic_header_without_a_layout_file(monkeypatch, tmp_path):
    monkeypatch.setattr(pin_view_module, "layout_dir", lambda: tmp_path)
    _, views = _template("motion_light", "arduino_uno", False)
    pv = views["pin_view"]
    assert pv["board"]["generic"] is True and len(pv["headers"]) == 2
    order = [pos["pin"] for h in pv["headers"] for pos in h["positions"]]
    assert order == [p.name for p in default_catalogue().get("arduino_uno_r3").pins]


# ── artifact chain + API ─────────────────────────────────────────────────────
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(citations, "find_citation", lambda cid, q, top_k=3: [])
    svc = make_service(tmp_path)
    app.dependency_overrides[get_service] = lambda: svc
    app.dependency_overrides[get_llm] = lambda: FixtureLLM("decompose_motion_light", "modify_replace_controller")
    yield TestClient(app), svc
    app.dependency_overrides.clear()


def test_architecture_endpoint_and_artifacts(client):
    http, svc = client
    body = http.post("/api/projects", json={"message": "a light that turns on when someone walks past"}).json()
    pid, vid = body["project"]["id"], body["version"]["id"]
    _, _, artifacts = svc.get(pid)
    assert set(ARCHITECTURE) <= {a.artifact_type for a in artifacts}
    got = http.get(f"/api/projects/{pid}/versions/{vid}/architecture")
    assert got.status_code == 200 and set(got.json()) == set(ARCHITECTURE)
    assert {n["column"] for n in got.json()["block_diagram"]["nodes"]} >= {"input", "controller", "output"}
    assert http.get(f"/api/projects/{pid}/versions/00000000-0000-0000-0000-000000000000/architecture").status_code == 404

    # a version stored before the views existed gets them built once and stored
    from Backend.app.project.db import Artifact
    with svc.sessions.begin() as session:
        for a in session.query(Artifact).filter(Artifact.project_version_id == vid,
                                                Artifact.artifact_type.in_(ARCHITECTURE)):
            session.delete(a)
    again = http.get(f"/api/projects/{pid}/versions/{vid}/architecture").json()
    assert again == got.json()
    _, _, artifacts = svc.get(pid)
    assert sorted(a.artifact_type for a in artifacts if a.artifact_type in ARCHITECTURE) == sorted(ARCHITECTURE)

    # a change that rewires rebuilds the views; their input hashes tie them to the circuit
    changed = http.post(f"/api/projects/{pid}/messages", json={"message": "use an Arduino Uno instead"}).json()
    assert set(ARCHITECTURE) <= set(changed["impact"]["rebuilt_artifacts"])
