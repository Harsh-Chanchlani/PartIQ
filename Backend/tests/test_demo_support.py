"""Demo support for the UI: mock fixture routing, the opt-in catalogue overlay, catalogue status, API timestamps."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from Backend.app import catalogue, citations
from Backend.app.config import get_settings
from Backend.app.llm import get_llm
from Backend.app.main import app
from Backend.app.project.api import get_service
from Backend.app.project.mock_routing import pick_fixture
from Backend.tests.project_support import FixtureLLM, make_service


@pytest.mark.parametrize("message, fixture", [
    ("Monitor my plant: soil moisture, temperature, humidity and light level", "decompose_plant_monitor"),
    ("Water my balcony plant when the soil is dry", "decompose_irrigation"),
    ("Turn on a light when someone walks past", "decompose_motion_light"),
    ("A temperature alarm with a display", "decompose_temperature_alarm"),
    ("Detect gas leaks", "decompose_gas_alarm"),
    ("something else entirely", "decompose_plant_monitor"),
])
def test_decompose_routing(message, fixture):
    assert pick_fixture("decompose", message) == fixture


@pytest.mark.parametrize("message, fixture", [
    ("Use an Arduino Uno instead", "modify_replace_controller"),
    ("go back to the ESP32", "modify_replace_controller_esp32"),
    ("Remove Wi-Fi", "modify_set_wifi_off"),
    ("I don't need wifi, turn it off", "modify_set_wifi_off"),
    ("add wifi please", "modify_set_wifi_on"),
    ("rename it to Balcony monitor", "modify_rename"),
    ("Add a light sensor", "modify_add_light_sensor"),
    ("hold the light for 60 seconds", "modify_set_parameter"),
    ("make it better", "modify_unclear"),
])
def test_modify_routing(message, fixture):
    assert pick_fixture("modify", message) == fixture


def test_every_routed_fixture_exists():
    from Backend.app.project.mock_routing import DECOMPOSE_RULES, DEFAULTS, MODIFY_RULES

    names = {f for _, f in DECOMPOSE_RULES + MODIFY_RULES} | set(DEFAULTS.values())
    missing = [n for n in names if not (get_settings().fixtures_dir / f"{n}.json").is_file()]
    assert missing == []


def test_overlay_is_off_by_default_and_opt_in(monkeypatch):
    assert catalogue.overlay_path() is None
    assert not any(c.id.startswith("test_") for c in catalogue.default_catalogue().all())
    monkeypatch.setenv("CATALOGUE_OVERLAY", "tests/fixtures/modeb_overlay.json")
    get_settings.cache_clear()
    catalogue.default_catalogue.cache_clear()
    cat = catalogue.default_catalogue()
    assert "test_th_i2c" in {c.id for c in cat.all()}
    assert cat.get("soil_cap_v12").capabilities == ["sense.soil_moisture"]
    status = TestClient(app).get("/api/catalogue/status").json()
    assert status["demo_overlay"] is True and status["with_capabilities"] > 0


def test_catalogue_status_on_the_real_catalogue():
    assert TestClient(app).get("/api/catalogue/status").json() == {
        "components": 52, "with_capabilities": 35, "demo_overlay": False}


def test_mock_service_routes_messages_to_fixtures(tmp_path, monkeypatch):
    """No fixture override: the service picks fixtures from the message (the offline UI demo)."""
    monkeypatch.setattr(citations, "find_citation", lambda cid, q, top_k=3: [])
    svc = make_service(tmp_path)
    created = svc.create("Monitor my plant: soil moisture, temperature, humidity and light level over Wi-Fi")
    assert created.result.mode == "dynamic"
    assert svc.post_message(created.project.id, "Use an Arduino Uno instead").status == "NEEDS_CLARIFICATION"
    assert svc.post_message(created.project.id, "Remove Wi-Fi").version.version_number == 2
    swapped = svc.post_message(created.project.id, "Use an Arduino Uno instead")
    assert swapped.version.version_number == 3
    assert [(c.old, c.new) for c in swapped.impact.changed_components if c.role == "controller"] == [
        ("esp32_devkit_v1", "arduino_uno_r3")]


def test_api_timestamps_are_utc_and_list_shows_version_numbers(tmp_path, monkeypatch):
    monkeypatch.setattr(citations, "find_citation", lambda cid, q, top_k=3: [])
    svc = make_service(tmp_path)
    app.dependency_overrides[get_service] = lambda: svc
    app.dependency_overrides[get_llm] = lambda: FixtureLLM("decompose_motion_light", "modify_set_parameter")
    try:
        client = TestClient(app)
        pid = client.post("/api/projects", json={"message": "motion light"}).json()["project"]["id"]
        client.post(f"/api/projects/{pid}/messages", json={"message": "hold for 60 seconds"})
        [listed] = client.get("/api/projects").json()
        assert listed["current_version_number"] == 2
        assert datetime.fromisoformat(listed["updated_at"]).utcoffset().total_seconds() == 0
        detail = client.get(f"/api/projects/{pid}").json()
        assert detail["project"]["current_version_number"] == 2
        assert datetime.fromisoformat(detail["version"]["created_at"]).tzinfo is not None
        message = client.get(f"/api/projects/{pid}/messages").json()[-1]
        assert "set parameter HOLD_SECONDS → 60" in message["content"]
    finally:
        app.dependency_overrides.clear()
