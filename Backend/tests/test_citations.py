from types import SimpleNamespace

import numpy as np
import pytest

from Backend.app import citations
from Backend.app.citations import find_citation


class FakeEmbedder:
    def embed(self, texts):
        return np.ones((len(texts), 4), dtype=np.float32)


class FakeQdrant:
    def __init__(self, points=None, error=None):
        self.points, self.error, self.calls = points or [], error, []

    def query_points(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(points=self.points)


def _point(file, page, text, component_id="esp32_devkit_v1"):
    return SimpleNamespace(payload={"filename": file, "page": page, "text": text, "component_id": component_id}, score=0.9)


@pytest.fixture
def fake(monkeypatch):
    def install(**kwargs):
        client = FakeQdrant(**kwargs)
        monkeypatch.setattr(citations, "_client", client)
        monkeypatch.setattr(citations, "_embedder", FakeEmbedder())
        return client
    return install


def test_filters_by_component_id(fake):
    client = fake(points=[_point("esp32.pdf", 2, "Operating voltage 3.0 V to 3.6 V")])
    result = find_citation("esp32_devkit_v1", "supply voltage")
    call = client.calls[0]
    condition = call["query_filter"].must[0]
    assert condition.key == "component_id" and condition.match.value == "esp32_devkit_v1"
    assert call["collection_name"] == "component_documents"
    assert call["query"] == [1.0, 1.0, 1.0, 1.0]
    assert [(c.file, c.page) for c in result] == [("esp32.pdf", 2)]
    assert result[0].text_snippet == "Operating voltage 3.0 V to 3.6 V"


def test_top_k_dedupes_pages_and_trims_snippets(fake):
    fake(points=[
        _point("a.pdf", 1, "first"),
        _point("a.pdf", 1, "same page again"),
        _point("a.pdf", 2, "x\n\n" * 400),
        _point("a.pdf", 3, "third"),
        _point("a.pdf", 4, "fourth"),
    ])
    result = find_citation("esp32_devkit_v1", "q", top_k=3)
    assert [c.page for c in result] == [1, 2, 3]
    assert len(result[1].text_snippet) <= 300 and "\n" not in result[1].text_snippet


def test_skips_points_with_missing_fields(fake):
    fake(points=[SimpleNamespace(payload={"filename": "a.pdf", "text": "no page"}, score=1),
                 SimpleNamespace(payload=None, score=1),
                 _point("a.pdf", 5, "")])
    assert find_citation("esp32_devkit_v1", "q") == []


def test_nothing_matches_returns_empty(fake):
    fake(points=[])
    assert find_citation("esp32_devkit_v1", "q") == []


@pytest.mark.parametrize("error", [ConnectionError("qdrant down"), RuntimeError("collection not found")])
def test_errors_return_empty(fake, error):
    fake(error=error)
    assert find_citation("esp32_devkit_v1", "supply voltage") == []


def test_embedder_failure_returns_empty(monkeypatch):
    def boom():
        raise OSError("model not cached")

    monkeypatch.setattr(citations, "get_embedder", boom)
    assert find_citation("esp32_devkit_v1", "q") == []


def test_no_qdrant_configured_returns_empty(monkeypatch):
    citations.reset_singletons()
    monkeypatch.setattr(citations, "_embedder", FakeEmbedder())
    monkeypatch.setenv("QDRANT_URL", "")
    monkeypatch.setenv("QDRANT_PATH", "")
    from Backend.app.config import Settings
    monkeypatch.setattr(citations, "get_settings", lambda: Settings(_env_file=None))
    assert find_citation("esp32_devkit_v1", "q") == []
    citations.reset_singletons()


def test_bad_arguments_return_empty(fake):
    client = fake(points=[_point("a.pdf", 1, "x")])
    assert find_citation("", "q") == [] and find_citation("x", "  ") == [] and find_citation("x", "q", top_k=0) == []
    assert client.calls == []


def test_singletons_are_cached(monkeypatch):
    citations.reset_singletons()
    created = []

    class FakeClient:
        def __init__(self, **kwargs):
            created.append(kwargs)

        def close(self):
            pass

    monkeypatch.setattr(citations, "QdrantClient", FakeClient)
    monkeypatch.setenv("QDRANT_URL", "http://qdrant.test:6333")
    from Backend.app.config import get_settings
    get_settings.cache_clear()
    assert citations.get_qdrant_client() is citations.get_qdrant_client()
    assert len(created) == 1 and created[0]["url"] == "http://qdrant.test:6333"
    citations.reset_singletons()
