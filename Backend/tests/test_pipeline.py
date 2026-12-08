"""End-to-end generate() and API routes, mock LLM, no Qdrant."""

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from Backend.app import citations
from Backend.app.llm import LLMClient, LLMError, get_llm
from Backend.app.main import app
from Backend.app.pipeline import PipelineError, generate
from Backend.app.requirements import extract_requirements
from Backend.app.schemas import Requirements

FIXTURES = ["requirements_irrigation", "requirements_water_level", "requirements_motion_light"]
client = TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def no_qdrant(monkeypatch):
    monkeypatch.setattr(citations, "find_citation", lambda cid, q, top_k=3: [])
    yield
    app.dependency_overrides.clear()


def _req(fixture):
    return extract_requirements("demo", [], fixture=fixture)


@pytest.mark.parametrize("fixture", FIXTURES)
def test_generate_each_fixture(fixture):
    req = _req(fixture)
    result = generate(req)
    assert result.parts and result.wiring and result.checks
    assert "void setup" in result.firmware["sketch.ino"] and "README.md" in result.firmware
    assert result.wokwi_diagram["parts"]
    assert (result.bom_total_inr or 0) > 0 or result.bom_partial
    assert result.explanation and result.simulation_notes
    assert not [c for c in result.checks if c.status == "FAIL"]
    assert {"select", "pins", "checks", "firmware", "wokwi", "bom", "explain", "total"} <= set(result.timings_ms)
    for net, pin in result.pin_map.items():  # firmware and diagram use the same pin map
        token = pin.removeprefix("GPIO").removeprefix("D")
        assert f"_PIN {token}" in result.firmware["sketch.ino"]


def test_generate_with_unsatisfiable_requirements():
    with pytest.raises(PipelineError) as info:
        generate(Requirements(project_type="irrigation", wifi=True, controller="arduino_uno"))
    assert info.value.error_code == "no_matching_parts" and info.value.status_code == 422


# ── routes ───────────────────────────────────────────────────────────────────
def test_api_generate():
    body = client.post("/api/generate", json={"requirements": _req(FIXTURES[0]).model_dump()}).json()
    assert body["project_type"] == "irrigation" and body["pin_map"] and body["firmware"]["sketch.ino"]


def test_api_generate_error_shape():
    response = client.post("/api/generate", json={"requirements": {"project_type": "irrigation", "wifi": True,
                                                                    "controller": "arduino_uno"}})
    assert response.status_code == 422
    assert set(response.json()) == {"error_code", "message"} and response.json()["error_code"] == "no_matching_parts"


def test_api_validation_error_shape():
    response = client.post("/api/generate", json={"requirements": {"project_type": "rocket"}})
    assert response.status_code == 422 and response.json()["error_code"] == "invalid_request"
    assert "Traceback" not in response.text


def test_api_unexpected_error_hides_details(monkeypatch):
    from Backend.app import main

    def boom(*a, **k):
        raise RuntimeError("secret internal detail http://127.0.0.1:8000/v1")

    monkeypatch.setattr(main, "generate", boom)
    response = client.post("/api/generate", json={"requirements": _req(FIXTURES[0]).model_dump()})
    assert response.status_code == 500 and response.json()["error_code"] == "internal_error"
    assert "secret" not in response.text and "127.0.0.1" not in response.text and "Traceback" not in response.text


def test_api_from_chat_generates_when_complete():
    body = client.post("/api/generate/from-chat", json={"message": "water my plant", "history": []}).json()
    assert body["parts"] and body["questions"] == []


def test_api_from_chat_returns_questions():
    class Questions(LLMClient):
        def chat_json(self, system, user, schema, fixture):
            return super().chat_json(system, user, schema, "requirements_needs_questions")

    app.dependency_overrides[get_llm] = lambda: Questions()
    body = client.post("/api/generate/from-chat", json={"message": "water my plants"}).json()
    assert len(body["questions"]) == 3 and "parts" not in body and body["requirements"]["project_type"] == "irrigation"


def test_api_from_chat_llm_down():
    class Down(LLMClient):
        def chat_json(self, *a, **k):
            raise LLMError("connect to http://127.0.0.1:8000/v1 failed")

    app.dependency_overrides[get_llm] = lambda: Down()
    response = client.post("/api/generate/from-chat", json={"message": "water my plants"})
    assert response.status_code == 502 and response.json()["error_code"] == "llm_unavailable"
    assert "127.0.0.1" not in response.text


def test_api_components():
    body = client.get("/api/components").json()
    assert len(body) == 52 and {"id", "category", "pins", "specs"} <= set(body[0])


def test_api_export_bom_csv():
    result = client.post("/api/generate", json={"requirements": _req(FIXTURES[2]).model_dump()}).json()
    response = client.post("/api/export/bom.csv", json={k: result[k] for k in ("bom", "bom_total_inr", "bom_partial")})
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/csv")
    assert response.text.startswith("component_id,name") and "TOTAL" in response.text


def test_api_export_firmware_zip():
    result = client.post("/api/generate", json={"requirements": _req(FIXTURES[0]).model_dump()}).json()
    response = client.post("/api/export/firmware.zip", json={
        "project_type": "irrigation", "firmware": result["firmware"], "wokwi_diagram": result["wokwi_diagram"]})
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    assert sorted(names) == ["irrigation/README.md", "irrigation/diagram.json", "irrigation/irrigation.ino"]
    diagram = json.loads(zipfile.ZipFile(io.BytesIO(response.content)).read("irrigation/diagram.json"))
    assert diagram == result["wokwi_diagram"]


def test_api_export_firmware_rejects_unsafe_names():
    response = client.post("/api/export/firmware.zip", json={
        "project_type": "irrigation", "firmware": {"sketch.ino": "x", "../evil.sh": "y"}})
    assert response.status_code == 422 and response.json()["error_code"] == "invalid_request"


def test_api_404_shape():
    response = client.get("/api/nope")
    assert response.status_code == 404 and response.json()["error_code"] == "not_found"
