"""Catalogue helpers (by_capability, search, tree), their API routes and the Tier A selection rule."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from Backend.app import catalogue as catalogue_module
from Backend.app.catalogue import Catalogue, load_catalogue
from Backend.app.main import app
from Backend.app.projects import get_template
from Backend.app.schemas import Component, Requirements
from Backend.app.selector import SelectionError, select_parts

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "nextgen_parts.json"
SHIPPED = load_catalogue()
# tier/capability logic is tested on a frozen catalogue (20 Tier A, 32 Tier B), independent of catalogue edits
FROZEN = load_catalogue(Path(__file__).resolve().parent / "fixtures" / "modeb_base_components.json")
TEST_PARTS = [Component.model_validate(p) for p in json.loads(FIXTURE.read_text(encoding="utf-8"))]
CAT = Catalogue(FROZEN.all() + TEST_PARTS)


# ── by_capability ────────────────────────────────────────────────────────────
def test_by_capability_defaults_to_tier_a():
    assert [c.id for c in CAT.by_capability("sense.temperature")] == ["test_i2c_env_a", "test_i2c_env_b"]


def test_by_capability_other_tiers():
    tier_b = [c.id for c in CAT.by_capability("sense.temperature", tier="B")]
    assert [i for i in tier_b if i.startswith("test_")] == ["test_partial_temp"]
    assert {"dht22", "ds18b20_probe", "bme280_module", "bmp280_module"} <= set(tier_b)  # shipped Tier B sensors
    assert len([c for c in CAT.by_capability("sense.temperature", tier=None) if c.id.startswith("test_")]) == 4
    assert [c.id for c in CAT.by_capability("comm.bluetooth")] == ["esp32_devkit_v1"]


def test_shipped_tiers_and_capabilities():
    """The 52 manually verified parts are Tier A; the 16 Dec 2026 batch parts stay Tier B until promoted."""
    assert len(SHIPPED) == 68
    assert sum(c.tier == "A" for c in SHIPPED.all()) == 52 and sum(c.tier == "B" for c in SHIPPED.all()) == 16
    assert SHIPPED.get("mq2_module").tier == "B" and SHIPPED.get("arduino_mega_2560").tier == "B"
    assert SHIPPED.get("pir_hc_sr501").capabilities == ["sense.motion"]
    # the frozen test catalogue keeps the earlier split: the 20 original parts A, the 32 expansion parts B
    assert sum(c.tier == "A" for c in FROZEN.all()) == 20 and sum(c.tier == "B" for c in FROZEN.all()) == 32


# ── search ───────────────────────────────────────────────────────────────────
def test_search_tier_a_first_and_tier_b_flagged():
    hits = CAT.search("test temperature")
    assert [h.id for h in hits] == ["test_partial_temp"]  # tier C "listed only" is excluded
    assert hits[0].partial_data is True
    family = CAT.search("TEST_ENV_FAMILY")  # family_id, case-insensitive
    assert [h.id for h in family] == ["test_i2c_env_a", "test_i2c_env_b", "test_partial_temp"]
    assert [h.partial_data for h in family] == [False, False, True]


def test_search_matches_part_number_and_needs_every_word():
    assert [h.id for h in CAT.search("tenv-b")] == ["test_i2c_env_b"]
    assert [h.id for h in CAT.search("esp32 devkit")] == ["esp32_devkit_v1"]
    assert CAT.search("esp32 pump") == []
    assert CAT.search("   ") == []


def test_search_limit():
    assert len(CAT.search("test", limit=2)) == 2


# ── tree ─────────────────────────────────────────────────────────────────────
def test_tree_groups_by_category_subcategory_family():
    tree = CAT.tree()
    env = tree["env_sensor"]
    assert [c.id for c in env["environment"]["test_env_family"]] == ["test_i2c_env_a", "test_i2c_env_b", "test_partial_temp"]
    assert "test_listed_only" not in {c.id for sub in env.values() for fam in sub.values() for c in fam}
    # no subcategory → "general"; no family_id → the part is its own family
    assert [c.id for c in tree["microcontroller"]["general"]["esp32_devkit_v1"]] == ["esp32_devkit_v1"]
    assert tree["microcontroller"]["general"]["test_partial_controller"][0].partial_data is True


def test_tree_lists_every_shipped_part():
    ids = {c.id for sub in SHIPPED.tree().values() for fam in sub.values() for parts in fam.values() for c in parts}
    assert ids == {c.id for c in SHIPPED.all()}


# ── API ──────────────────────────────────────────────────────────────────────
@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("Backend.app.main.default_catalogue", lambda: CAT)
    return TestClient(app)


def test_api_tree(client):
    body = client.get("/api/components/tree").json()
    part = body["env_sensor"]["environment"]["test_env_family"][2]
    assert part["id"] == "test_partial_temp" and part["tier"] == "B" and part["partial_data"] is True
    assert "pins" not in part and "specs" not in part


def test_api_search(client):
    body = client.get("/api/components/search", params={"q": "tenv"}).json()
    assert [p["id"] for p in body] == ["test_i2c_env_a", "test_i2c_env_b", "test_partial_temp"]


def test_api_search_needs_a_query(client):
    response = client.get("/api/components/search")
    assert response.status_code == 422 and response.json()["error_code"] == "invalid_request"
    assert client.get("/api/components/search", params={"q": ""}).status_code == 422


def test_api_routes_on_shipped_catalogue():
    client = TestClient(app)
    assert [p["id"] for p in client.get("/api/components/search", params={"q": "esp32"}).json()] == ["esp32_devkit_v1"]
    assert "microcontroller" in client.get("/api/components/tree").json()
    assert len(client.get("/api/components").json()) == len(SHIPPED)  # old route unchanged


def test_module_shortcuts_use_default_catalogue():
    catalogue_module.default_catalogue.cache_clear()
    assert {"dht22", "ds18b20_probe"} <= {c.id for c in catalogue_module.by_capability("sense.temperature")}
    assert [h.id for h in catalogue_module.search("1N4007")] == ["diode_1n4007"]
    assert "pump" in catalogue_module.tree()


# ── selection only uses Tier A ───────────────────────────────────────────────
def test_tier_b_part_is_never_auto_selected():
    """The Tier B controller is cheapest (₹1) but must not be picked."""
    req = Requirements(project_type="motion_light", wifi=False)
    parts = select_parts(req, get_template("motion_light"), CAT, cite=False)
    controller = next(p for p in parts if p.role == "controller")
    assert controller.component_id != "test_partial_controller"
    assert "test_partial_controller" not in controller.alternatives


def test_role_pinned_to_tier_b_part_fails_selection():
    downgraded = {c.id: c for c in SHIPPED.all()}
    downgraded["res_220"] = downgraded["res_220"].model_copy(update={"tier": "B"})
    with pytest.raises(SelectionError, match="Tier B"):
        select_parts(Requirements(project_type="irrigation", wifi=False), get_template("irrigation"),
                     Catalogue(list(downgraded.values())), cite=False)
