"""HTTP tests for /api/projects… and /api/artifacts/{id}/download (temp SQLite, fixture LLM)."""

import pytest
from fastapi.testclient import TestClient

from Backend.app import citations
from Backend.app.llm import get_llm
from Backend.app.main import app
from Backend.app.project.api import get_service
from Backend.tests.project_support import FixtureLLM, make_service

MISSING = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(citations, "find_citation", lambda cid, q, top_k=3: [])
    svc = make_service(tmp_path)
    llm = FixtureLLM("decompose_motion_light", "modify_replace_controller")
    app.dependency_overrides[get_service] = lambda: svc
    app.dependency_overrides[get_llm] = lambda: llm
    yield TestClient(app), llm, tmp_path
    app.dependency_overrides.clear()


def test_full_project_flow(ctx):
    client, llm, tmp_path = ctx
    created = client.post("/api/projects", json={"message": "a light that turns on when someone walks past"})
    assert created.status_code == 201
    body = created.json()
    pid, v1 = body["project"]["id"], body["version"]["id"]
    assert body["status"] == "UPDATED" and body["project"]["mode"] == "template"
    assert body["version"]["version_number"] == 1 and body["version"]["status"] == "CURRENT"
    assert body["version"]["result"]["firmware"]["sketch.ino"]
    assert str(tmp_path) not in created.text and "storage_path" not in created.text  # no server paths

    assert [p["id"] for p in client.get("/api/projects").json()] == [pid]
    detail = client.get(f"/api/projects/{pid}").json()
    assert detail["version"]["id"] == v1 and len(detail["version"]["artifacts"]) == 13
    assert detail["version"]["result"]["parts"] == body["version"]["result"]["parts"]

    changed = client.post(f"/api/projects/{pid}/messages", json={"message": "use an Arduino Uno instead"}).json()
    assert changed["status"] == "UPDATED" and changed["version"]["version_number"] == 2
    impact = changed["impact"]
    assert impact["requested"]["kind"] == "replace_controller"
    assert impact["changed_components"] == [{"role": "controller", "old": "esp32_devkit_v1", "new": "arduino_uno_r3"}]
    assert "pin_map" in impact["rebuilt_artifacts"]

    versions = client.get(f"/api/projects/{pid}/versions").json()
    assert [(v["version_number"], v["status"]) for v in versions] == [(1, "SUPERSEDED"), (2, "CURRENT")]
    v1_detail = client.get(f"/api/projects/{pid}/versions/{v1}").json()
    assert v1_detail["result"]["parts"][0]["component_id"] == "esp32_devkit_v1"

    restored = client.post(f"/api/projects/{pid}/versions/{v1}/restore")
    assert restored.status_code == 201 and restored.json()["version_number"] == 3
    assert [v["status"] for v in client.get(f"/api/projects/{pid}/versions").json()] == ["SUPERSEDED", "SUPERSEDED", "CURRENT"]

    messages = client.get(f"/api/projects/{pid}/messages").json()
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant", "assistant"]
    assert messages[3]["structured_data"]["impact"]["requested"]["kind"] == "replace_controller"


def test_download_artifacts(ctx):
    client, _, _ = ctx
    body = client.post("/api/projects", json={"message": "motion light"}).json()
    artifacts = {a["artifact_type"]: a for a in body["version"]["artifacts"]}
    parts = client.get(artifacts["parts"]["download_url"])
    assert parts.status_code == 200 and parts.headers["content-type"].startswith("application/json")
    assert parts.json()[0]["role"] == "controller"
    explanation = client.get(artifacts["explanation"]["download_url"])
    assert explanation.headers["content-type"].startswith("text/markdown") and explanation.text
    assert 'filename="explanation.md"' in explanation.headers["content-disposition"]


def test_rename_and_soft_delete(ctx):
    client, _, _ = ctx
    pid = client.post("/api/projects", json={"message": "motion light"}).json()["project"]["id"]
    renamed = client.patch(f"/api/projects/{pid}", json={"name": "Hall light"})
    assert renamed.json()["name"] == "Hall light"
    assert len(client.get(f"/api/projects/{pid}/versions").json()) == 1  # rename via PATCH: no new version
    assert client.delete(f"/api/projects/{pid}").status_code == 204
    assert client.get("/api/projects").json() == []
    assert client.get(f"/api/projects/{pid}").status_code == 404


@pytest.mark.parametrize("path", [
    f"/api/projects/{MISSING}", f"/api/projects/{MISSING}/messages", f"/api/projects/{MISSING}/versions",
    "/api/projects/not-a-uuid", f"/api/artifacts/{MISSING}/download", "/api/artifacts/..%2F..%2Fsecret/download",
])
def test_unknown_ids_404(ctx, path):
    client, _, _ = ctx
    response = client.get(path)
    assert response.status_code == 404 and response.json()["error_code"] == "not_found"


def test_unknown_version_404(ctx):
    client, _, _ = ctx
    pid = client.post("/api/projects", json={"message": "motion light"}).json()["project"]["id"]
    assert client.get(f"/api/projects/{pid}/versions/{MISSING}").status_code == 404
    assert client.post(f"/api/projects/{pid}/versions/{MISSING}/restore").status_code == 404
    assert client.post(f"/api/projects/{MISSING}/messages", json={"message": "x"}).status_code == 404


def test_llm_down_is_503_and_stores_nothing(ctx):
    client, llm, _ = ctx
    pid = client.post("/api/projects", json={"message": "motion light"}).json()["project"]["id"]
    llm.down = True
    for response in (client.post("/api/projects", json={"message": "x"}),
                     client.post(f"/api/projects/{pid}/messages", json={"message": "use an uno"})):
        assert response.status_code == 503 and response.json()["error_code"] == "llm_unavailable"
        assert "127.0.0.1" not in response.text
    assert len(client.get("/api/projects").json()) == 1
    assert len(client.get(f"/api/projects/{pid}/versions").json()) == 1


def test_clarification_returns_question(ctx):
    client, llm, _ = ctx
    pid = client.post("/api/projects", json={"message": "motion light"}).json()["project"]["id"]
    llm.modify = "modify_unclear"
    body = client.post(f"/api/projects/{pid}/messages", json={"message": "make it better"}).json()
    assert body["status"] == "NEEDS_CLARIFICATION" and body["version"] is None and body["question"]


def test_existing_routes_still_work(ctx):
    client, _, _ = ctx
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/api/components").status_code == 200
    generated = client.post("/api/generate", json={"requirements": {"project_type": "motion_light", "wifi": False}})
    assert generated.status_code == 200 and generated.json()["mode"] == "template"


def test_validation_errors(ctx):
    client, _, _ = ctx
    assert client.post("/api/projects", json={"message": ""}).status_code == 422
    pid = client.post("/api/projects", json={"message": "motion light"}).json()["project"]["id"]
    assert client.patch(f"/api/projects/{pid}", json={"name": ""}).status_code == 422


def test_startup_creates_tables_at_database_url(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, inspect

    from Backend.app.config import get_settings
    from Backend.app.project import api as project_api

    db = tmp_path / "startup.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db}")
    monkeypatch.setenv("RUNTIME_DIR", str(tmp_path / "runtime"))
    get_settings.cache_clear()
    monkeypatch.setattr(project_api, "_service", None)
    with TestClient(app):  # runs the lifespan (startup)
        pass
    assert {"projects", "messages", "project_versions", "artifacts"} <= set(inspect(create_engine(f"sqlite:///{db}")).get_table_names())
    assert project_api._service.runtime_dir == (tmp_path / "runtime").resolve()


def test_relative_sqlite_path_is_under_backend(monkeypatch):
    from Backend.app.config import BACKEND_DIR, Settings

    monkeypatch.delenv("DATABASE_URL", raising=False)  # conftest points tests at a temp database
    monkeypatch.delenv("RUNTIME_DIR", raising=False)

    assert Settings(_env_file=None).resolved_database_url() == f"sqlite:///{BACKEND_DIR}/data/runtime/protopilot.db"
    assert Settings(_env_file=None, database_url="sqlite:////abs/x.db").resolved_database_url() == "sqlite:////abs/x.db"
    assert Settings(_env_file=None).resolved_runtime_dir() == BACKEND_DIR / "data" / "runtime"
