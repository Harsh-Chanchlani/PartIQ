"""Datasheet registry and the Ask datasheets endpoint. Temporary database, fake Qdrant/LLM; the curated PDFs are the
real files in Backend/data/datasheets (read only)."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient, models

from Backend.app.catalogue import load_catalogue
from Backend.app.llm import LLMClient, LLMError, get_llm
from Backend.app.main import app
from Backend.app.uploads import qa
from Backend.app.uploads import registry as registry_module
from Backend.app.uploads.api import get_datasheet_service
from Backend.app.uploads.registry import get_registry, title_from_file
from Backend.app.uploads.service import DatasheetService
from Backend.tests.project_support import make_service

SG90 = "sg90_servo__towerpro__sg90__datasheet.pdf"
RES = "resistors__yageo__cfr-series__datasheet.pdf"
MAPPING = {"sg90_servo": [SG90], "res_220": [RES], "res_10k": [RES]}


@pytest.fixture
def api(tmp_path):
    projects = make_service(tmp_path)
    svc = DatasheetService(projects.sessions, tmp_path / "runtime", catalogue=load_catalogue(),
                           qdrant_factory=lambda: QdrantClient(":memory:"), run_inline=True)
    reg = get_registry(svc)
    reg.sync_curated(MAPPING, count_chunks=False)
    app.dependency_overrides[get_datasheet_service] = lambda: svc
    yield TestClient(app), reg
    app.dependency_overrides.clear()


def _id(reg, file_name):
    return next(r.id for r in reg.list(page_size=100)[0] if r.file_name == file_name)


# ── registry ─────────────────────────────────────────────────────────────────
def test_shared_pdf_is_one_entry_with_every_component(api):
    client, reg = api
    rows, total = reg.list(page_size=100)
    assert total == 2
    res = next(r for r in rows if r.file_name == RES)
    assert set(res.component_ids) == {"res_220", "res_10k"} and res.source == "curated" and res.page_count > 0


def test_list_search_filters_and_pagination(api):
    client, reg = api
    body = client.get("/api/datasheets", params={"q": "servo"}).json()
    assert [i["file_name"] for i in body["items"]] == [SG90] and body["total"] == 1
    assert client.get("/api/datasheets", params={"q": "res_10k"}).json()["items"][0]["file_name"] == RES  # by component
    assert client.get("/api/datasheets", params={"component_id": "res_220"}).json()["total"] == 1
    assert client.get("/api/datasheets", params={"source": "uploaded"}).json()["total"] == 0
    page2 = client.get("/api/datasheets", params={"page": 2, "page_size": 1}).json()
    assert page2["total"] == 2 and len(page2["items"]) == 1 and page2["page"] == 2


def test_detail_lists_linked_components(api):
    client, reg = api
    detail = client.get(f"/api/datasheets/{_id(reg, RES)}").json()
    assert {c["id"] for c in detail["components"]} == {"res_220", "res_10k"}
    assert detail["file_url"].endswith("/file") and detail["review_status"] == "reviewed"


def test_file_streams_registered_pdfs_only(api):
    client, reg = api
    ok = client.get(f"/api/datasheets/{_id(reg, SG90)}/file")
    assert ok.status_code == 200 and ok.headers["content-type"] == "application/pdf"
    assert ok.content.startswith(b"%PDF") and "inline" in ok.headers["content-disposition"]
    for bad in ("not-a-real-id", "..%2F..%2Fsecrets", "cur-0000000000000000"):
        assert client.get(f"/api/datasheets/{bad}/file").status_code == 404


def test_page_image_is_rendered_and_cached(api, tmp_path):
    client, reg = api
    entry_id = _id(reg, SG90)
    first = client.get(f"/api/datasheets/{entry_id}/pages/1.png")
    assert first.status_code == 200 and first.content.startswith(b"\x89PNG")
    cached = list((registry_module.get_settings().resolved_runtime_dir() / "page_cache").glob("*.png"))
    assert cached
    assert client.get(f"/api/datasheets/{entry_id}/pages/999.png").status_code == 404


def test_delete_curated_is_forbidden(api):
    client, reg = api
    response = client.delete(f"/api/datasheets/{_id(reg, SG90)}")
    assert response.status_code == 403 and response.json()["error_code"] == "CURATED_READ_ONLY"


def test_titles_come_from_catalogue_or_file_name():
    assert title_from_file("lm2596_buck__ti__lm2596__datasheet.pdf", None, None) == "TI LM2596 datasheet"
    assert title_from_file("x__a__b__datasheet.pdf", "Texas Instruments (TI)", "LM2596") == "Texas Instruments LM2596 datasheet"


# ── Ask datasheets ───────────────────────────────────────────────────────────
def test_scope_filters():
    assert qa.scope_filter([], []) is None
    flt = qa.scope_filter(["h1"], ["sg90_servo"])
    keys = {c.key: c.match.any for c in flt.should}
    assert keys == {"file_hash": ["h1"], "doc_hash": ["h1"], "component_id": ["sg90_servo"]}


def test_ask_scopes_reach_qdrant(api, monkeypatch):
    client, reg = api
    seen = []
    monkeypatch.setattr(qa, "search", lambda q, flt, top_k=4, **kw: seen.append(flt) or [])
    sg90 = reg.get(_id(reg, SG90))
    client.post("/api/datasheets/ask", json={"question": "supply voltage?", "datasheet_ids": [sg90.id]})
    client.post("/api/datasheets/ask", json={"question": "supply voltage?", "scope": "all"})
    client.post("/api/datasheets/ask", json={"question": "supply voltage?", "component_ids": ["res_220"]})
    assert {c.key: c.match.any for c in seen[0].should}["file_hash"] == [sg90.doc_hash]
    assert seen[1] is None  # all datasheets: no filter
    assert {c.key for c in seen[2].should} == {"component_id"}
    bad = client.post("/api/datasheets/ask", json={"question": "supply voltage?"})
    assert bad.status_code == 422  # "selected" with nothing selected


def test_no_relevant_passage_is_said_plainly(api, monkeypatch):
    client, reg = api
    monkeypatch.setattr(qa, "search", lambda *a, **k: [])
    body = client.post("/api/datasheets/ask", json={"question": "warp drive?", "scope": "all"}).json()
    assert body["no_answer"] is True and body["citations"] == [] and "No relevant passage" in body["answer"]


def test_weak_matches_count_as_no_answer_without_calling_the_llm(api, monkeypatch):
    client, reg = api
    weak = [{"file": SG90, "page": 1, "text": "Tiny servo", "source": "curated", "doc_hash": "x", "score": 0.004}]
    monkeypatch.setattr(qa, "search", lambda *a, **k: weak)

    class Boom(LLMClient):
        def chat_json(self, *a, **k):
            raise AssertionError("the LLM must not be called")

    app.dependency_overrides[get_llm] = lambda: Boom()
    body = client.post("/api/datasheets/ask", json={"question": "boiling point?", "scope": "all"}).json()
    assert body["no_answer"] is True


def test_answer_cites_registered_datasheets_and_history_reaches_the_prompt(api, monkeypatch):
    client, reg = api
    sg90 = reg.get(_id(reg, SG90))
    passage = [{"file": SG90, "page": 3, "text": "Operating Voltage = 4.0 to 7.2 volts", "source": "curated",
                "doc_hash": sg90.doc_hash, "score": 0.9}]
    monkeypatch.setattr(qa, "search", lambda *a, **k: passage)
    prompts = []

    class Capture(LLMClient):
        def chat_json(self, system, user, schema, fixture, structured=False):
            prompts.append(user)
            return super().chat_json(system, user, schema, fixture, structured)

    app.dependency_overrides[get_llm] = lambda: Capture()
    body = client.post("/api/datasheets/ask", json={
        "question": "and the maximum?", "datasheet_ids": [sg90.id],
        "history": [{"question": "What is the supply voltage range?", "answer": "4.0 to 7.2 V"}]}).json()
    assert body["citations"][0] == {**body["citations"][0], "datasheet_id": sg90.id, "file_name": SG90, "page": 3}
    assert body["no_answer"] is False and body["llm_offline"] is False
    assert "EARLIER IN THIS CONVERSATION" in prompts[0] and "supply voltage range" in prompts[0]


def test_hpc_offline_returns_passages_with_a_note(api, monkeypatch):
    client, reg = api
    passage = [{"file": SG90, "page": 3, "text": "Operating Voltage = 4.0 to 7.2 volts", "source": "curated",
                "doc_hash": "x", "score": 0.9}]
    monkeypatch.setattr(qa, "search", lambda *a, **k: passage)

    class Down(LLMClient):
        def chat_json(self, *a, **k):
            raise LLMError("connect to http://127.0.0.1:8000 failed")

    app.dependency_overrides[get_llm] = lambda: Down()
    response = client.post("/api/datasheets/ask", json={"question": "supply voltage?", "scope": "all"})
    body = response.json()
    assert response.status_code == 200 and body["llm_offline"] is True and body["served_by"] is None
    assert body["citations"][0]["page"] == 3 and "HPC model offline" in body["answer"] and "127.0.0.1" not in response.text
