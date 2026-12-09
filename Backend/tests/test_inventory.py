import pytest
from fastapi.testclient import TestClient

from Backend.app.catalogue import Catalogue, load_catalogue
from Backend.app.inventory import InventoryError, suggest_from_inventory
from Backend.app.main import app
from Backend.app.pipeline import generate

CAT = load_catalogue()
client = TestClient(app, raise_server_exceptions=False)
MOTION_KIT = ["esp32_devkit_v1", "pir_hc_sr501", "led_5mm_red", "res_220"]


def _by_type(results):
    return {r.project_type: r for r in results}


def test_full_kit_can_build_and_sorts_first():
    results = suggest_from_inventory(MOTION_KIT, CAT)
    assert [r.project_type for r in results][0] == "motion_light"
    motion = results[0]
    assert motion.can_build and motion.missing_roles == [] and motion.extra_cost_inr == 0.0
    assert {c.role: c.component_id for c in motion.covered_roles} == {
        "controller": "esp32_devkit_v1", "motion_sensor": "pir_hc_sr501", "led": "led_5mm_red", "led_resistor": "res_220"}
    counts = [len(r.missing_roles) for r in results]
    assert counts == sorted(counts) and len(results) == 3


def test_missing_roles_name_cheapest_option():
    water = _by_type(suggest_from_inventory(MOTION_KIT, CAT))["water_level_alarm"]
    assert not water.can_build
    missing = {m.role: m for m in water.missing_roles}
    assert set(missing) == {"level_sensor", "echo_divider", "buzzer"}  # ESP32 is 3.3 V → divider needed
    assert missing["level_sensor"].cheapest_option == "hc_sr04" and missing["echo_divider"].cheapest_option == "res_1k_2k"
    cost = sum(CAT.get(m.cheapest_option).price_inr for m in water.missing_roles)
    assert not water.extra_cost_partial and water.extra_cost_inr == pytest.approx(cost)


def test_conditional_role_follows_owned_controller():
    water = _by_type(suggest_from_inventory(["arduino_uno_r3", "hc_sr04"], CAT))["water_level_alarm"]
    assert "echo_divider" not in {m.role for m in water.missing_roles}  # 5 V Uno needs no divider
    assert water.controller == "arduino_uno_r3" and water.requirements.controller == "arduino_uno"


def test_pinned_component_needs_exact_part():
    motion = _by_type(suggest_from_inventory(["esp32_devkit_v1", "pir_hc_sr501", "led_5mm_red", "res_10k"], CAT))["motion_light"]
    assert [m.role for m in motion.missing_roles] == ["led_resistor"]  # a 10 kΩ does not stand in for the 220 Ω


def test_empty_inventory_uses_default_controller():
    results = suggest_from_inventory([], CAT)
    assert all(not r.can_build and r.covered_roles == [] for r in results)
    assert all(r.missing_roles[0].role == "controller" for r in results)


def test_extra_cost_with_prices():
    data = [c.model_copy(update={"price_inr": 100.0, "price_source": "test"}) for c in CAT.all()]
    water = _by_type(suggest_from_inventory(MOTION_KIT, Catalogue(data)))["water_level_alarm"]
    assert water.extra_cost_inr == 300.0 and water.extra_cost_partial is False


def test_unknown_id_rejected():
    with pytest.raises(InventoryError):
        suggest_from_inventory(["flux_capacitor"], CAT)


def test_suggested_requirements_generate(monkeypatch):
    from Backend.app import citations
    monkeypatch.setattr(citations, "find_citation", lambda cid, q, top_k=3: [])
    for suggestion in suggest_from_inventory(MOTION_KIT, CAT):
        assert generate(suggestion.requirements).parts


def test_api_suggest():
    body = client.post("/api/suggest-from-inventory", json={"component_ids": MOTION_KIT}).json()
    assert body[0]["project_type"] == "motion_light" and body[0]["can_build"] is True
    assert {"project_type", "can_build", "covered_roles", "missing_roles", "extra_cost_inr"} <= set(body[0])


def test_api_suggest_unknown_id():
    response = client.post("/api/suggest-from-inventory", json={"component_ids": ["nope"]})
    assert response.status_code == 422 and response.json()["error_code"] == "invalid_request"
