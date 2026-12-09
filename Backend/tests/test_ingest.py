"""Ingestion with real PartIQ extract/chunk code, a fake embedder and in-memory Qdrant."""

import hashlib
import re

import numpy as np
import pytest
from qdrant_client import QdrantClient, models

from Backend.app import citations, ingest
from Backend.app.catalogue import Catalogue
from Backend.app.citations import find_citation
from Backend.app.ingest import file_owners, file_to_component, ingest_datasheets
from Backend.app.schemas import Component

COLLECTION = "test_datasheets"


class FakeEmbedder:
    dim = 64

    def embed(self, texts):
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in re.findall(r"[a-z0-9]+", text.lower()):
                out[row, int(hashlib.md5(token.encode()).hexdigest(), 16) % self.dim] += 1
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1)


def _pdf(path, *pages):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=A4)
    for text in pages:
        # mid-page: pymupdf4llm (header=False) drops text in the top header band
        c.drawString(72, 450, text)
        c.drawString(72, 430, "See the electrical characteristics table for details.")
        c.showPage()
    c.save()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest, "MIN_CHARS_PER_PAGE", 0)  # the fixture PDFs hold one short line per page
    _pdf(tmp_path / "relay.pdf", "SRD-05VDC relay datasheet", "Coil voltage 5 VDC, coil current 71.4 mA")
    _pdf(tmp_path / "pump.pdf", "Mini submersible pump 3-6 V, 120 L/h")
    _pdf(tmp_path / "stray.pdf", "Not mapped to any component")
    catalogue = Catalogue([Component(id="relay_1ch_5v", name="Relay", category="relay_module"),
                           Component(id="pump_mini_5v", name="Pump", category="pump")])
    mapping = {"relay_1ch_5v": ["relay.pdf"], "pump_mini_5v": ["pump.pdf"]}
    client = QdrantClient(":memory:")
    return tmp_path, mapping, catalogue, client


def _payloads(client):
    points, _ = client.scroll(COLLECTION, limit=100, with_payload=True)
    return [p.payload for p in points]


def test_file_to_component():
    assert file_to_component({"a": ["a1.pdf", "a2.pdf"], "b": ["b.pdf"]}) == {"a1.pdf": "a", "a2.pdf": "a", "b.pdf": "b"}


def test_file_owners_keeps_every_owner_of_a_shared_pdf():
    assert file_owners({"r1": ["cfr.pdf"], "r2": ["cfr.pdf", "x.pdf"]}) == {"cfr.pdf": ["r1", "r2"], "x.pdf": ["r2"]}


def test_shared_pdf_is_ingested_once_per_component(env):
    """One resistor-family datasheet mapped to two parts: both get their own points, neither wipes the other."""
    folder, mapping, catalogue, client = env
    mapping["pump_mini_5v"] = ["relay.pdf"]  # second owner of relay.pdf (pump.pdf now unmapped)
    report = ingest_datasheets(folder, mapping, catalogue, client, FakeEmbedder(), COLLECTION)
    rows = [r for r in report if r["file"] == "relay.pdf"]
    assert [(r["component_id"], r["status"]) for r in rows] == [("relay_1ch_5v", "ingested"), ("pump_mini_5v", "ingested")]
    by_owner = {cid: [p for p in _payloads(client) if p["component_id"] == cid] for cid in ("relay_1ch_5v", "pump_mini_5v")}
    assert by_owner["relay_1ch_5v"] and len(by_owner["relay_1ch_5v"]) == len(by_owner["pump_mini_5v"])
    again = [r for r in ingest_datasheets(folder, mapping, catalogue, client, FakeEmbedder(), COLLECTION)
             if r["file"] == "relay.pdf"]
    assert {r["status"] for r in again} == {"skipped: already ingested"}


def test_component_without_catalogue_row_is_still_ingested(env):
    folder, mapping, catalogue, client = env
    mapping["bme280_module"] = mapping.pop("pump_mini_5v")  # mapped ahead of its workbook rows
    report = {r["file"]: r for r in ingest_datasheets(folder, mapping, catalogue, client, FakeEmbedder(), COLLECTION)}
    assert report["pump.pdf"]["status"] == "ingested" and report["pump.pdf"]["component_id"] == "bme280_module"


def test_ingest_tags_points_and_skips_unmapped(env):
    folder, mapping, catalogue, client = env
    report = {r["file"]: r for r in ingest_datasheets(folder, mapping, catalogue, client, FakeEmbedder(), COLLECTION)}
    assert report["relay.pdf"]["status"] == "ingested" and report["relay.pdf"]["chunks"] >= 2
    assert report["pump.pdf"]["status"] == "ingested"
    assert report["stray.pdf"]["status"].startswith("skipped: not in")

    payloads = _payloads(client)
    relay = [p for p in payloads if p["component_id"] == "relay_1ch_5v"]
    assert {p["page"] for p in relay} == {1, 2}
    sha = hashlib.sha256((folder / "relay.pdf").read_bytes()).hexdigest()
    assert all(p["file_hash"] == sha and p["filename"] == "relay.pdf" for p in relay)
    # PartIQ's existing metadata is kept alongside
    assert all({"document_id", "chunk_index", "text", "section", "is_table"} <= p.keys() for p in payloads)


def test_rerun_skips_by_hash(env):
    folder, mapping, catalogue, client = env
    ingest_datasheets(folder, mapping, catalogue, client, FakeEmbedder(), COLLECTION)
    count = client.count(COLLECTION).count
    again = ingest_datasheets(folder, mapping, catalogue, client, FakeEmbedder(), COLLECTION)
    assert {r["status"] for r in again if r["component_id"]} == {"skipped: already ingested"}
    assert client.count(COLLECTION).count == count


def test_bad_pdf_reported_not_raised(env):
    folder, mapping, catalogue, client = env
    (folder / "broken.pdf").write_bytes(b"not a pdf")
    mapping["pump_mini_5v"].append("broken.pdf")
    report = {r["file"]: r for r in ingest_datasheets(folder, mapping, catalogue, client, FakeEmbedder(), COLLECTION)}
    assert report["broken.pdf"]["status"].startswith("error")
    assert report["relay.pdf"]["status"] == "ingested"


def test_find_citation_end_to_end_filters_component(env, monkeypatch):
    folder, mapping, catalogue, client = env
    embedder = FakeEmbedder()
    ingest_datasheets(folder, mapping, catalogue, client, embedder, COLLECTION)
    monkeypatch.setattr(citations, "_client", client)
    monkeypatch.setattr(citations, "_embedder", embedder)
    monkeypatch.setenv("QDRANT_COLLECTION", COLLECTION)
    from Backend.app.config import get_settings
    get_settings.cache_clear()

    found = find_citation("relay_1ch_5v", "coil current mA", top_k=1)
    assert found and found[0].file == "relay.pdf" and found[0].page == 2 and "71.4" in found[0].text_snippet
    assert all(c.file == "pump.pdf" for c in find_citation("pump_mini_5v", "coil current mA"))
    assert find_citation("esp32_devkit_v1", "anything") == []
    flt = models.Filter(must=[models.FieldCondition(key="component_id", match=models.MatchValue(value="pump_mini_5v"))])
    assert client.count(COLLECTION, count_filter=flt).count >= 1


def test_pdf_with_almost_no_text_is_skipped(env, monkeypatch):
    tmp_path, mapping, catalogue, client = env
    monkeypatch.setattr(ingest, "MIN_CHARS_PER_PAGE", 200)  # the real threshold: these pages are ~60 chars
    report = ingest.ingest_datasheets(tmp_path, mapping, catalogue, client, object(), COLLECTION)
    rows = {r["file"]: r for r in report}
    assert rows["relay.pdf"]["status"].startswith("skipped: almost no text") and rows["relay.pdf"]["chunks"] == 0
