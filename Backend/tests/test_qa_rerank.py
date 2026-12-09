"""'Ask this datasheet' and the agent's ask_datasheet share one retrieval: dense candidates, then the reranker."""

from types import SimpleNamespace

import numpy as np

from Backend.app.design import tools
from Backend.app.uploads import qa


class FakeEmbedder:
    def embed(self, texts):
        return np.ones((len(texts), 4), dtype=np.float32)


class FakeQdrant:
    def __init__(self, texts):
        self.texts, self.limits = texts, []

    def collection_exists(self, name):
        return True

    def query_points(self, **kwargs):
        self.limits.append(kwargs["limit"])
        points = [SimpleNamespace(payload={"filename": "ds.pdf", "page": i + 1, "text": t}, score=1 - i / 100)
                  for i, t in enumerate(self.texts[: kwargs["limit"]])]
        return SimpleNamespace(points=points)


class FakeReranker:
    def rerank(self, query, passages, top_k, text_key="embed_text"):
        ranked = sorted(passages, key=lambda p: "45 V" in p[text_key], reverse=True)  # the answer first
        return [{**p, "rerank_score": 0.97 - i * 0.1} for i, p in enumerate(ranked[:top_k])]


TEXTS = [f"general description {i}" for i in range(15)] + ["Maximum supply voltage (VIN) 45 V"]


def test_retrieve_reranks_a_wider_candidate_set(monkeypatch):
    monkeypatch.setattr(tools, "_get_reranker", lambda: FakeReranker())
    client = FakeQdrant(TEXTS)
    out = qa.retrieve("lm2596_buck", "absolute maximum input voltage?", top_k=4, client=client,
                      embedder=FakeEmbedder(), collection="c", rerank=True)
    assert client.limits == [qa.RERANK_CANDIDATES]  # fetched 16 candidates for 4 results
    assert len(out) == 4 and out[0]["page"] == 16 and out[0]["score"] == 0.97  # page 16 was 16th by vector order
    assert "rerank_score" not in out[0]


def test_without_a_reranker_the_vector_order_is_kept(monkeypatch):
    monkeypatch.setattr(tools, "_get_reranker", lambda: False)  # USE_RERANKER=false or model missing
    out = qa.retrieve("x", "q", top_k=3, client=FakeQdrant(TEXTS), embedder=FakeEmbedder(), collection="c", rerank=True)
    assert [p["page"] for p in out] == [1, 2, 3] and out[0]["score"] is None


def test_a_failing_reranker_falls_back_to_vector_order(monkeypatch):
    class Broken:
        def rerank(self, *a, **k):
            raise RuntimeError("out of memory")

    monkeypatch.setattr(tools, "_get_reranker", lambda: Broken())
    out = qa.retrieve("x", "q", top_k=2, client=FakeQdrant(TEXTS), embedder=FakeEmbedder(), collection="c", rerank=True)
    assert [p["page"] for p in out] == [1, 2]


def test_agent_tool_uses_the_same_reranked_retrieval(monkeypatch):
    seen = {}

    def fake_retrieve(component_id, question, top_k=4, **kw):
        seen.update(component_id=component_id, top_k=top_k)
        return [{"file": "ds.pdf", "page": 5, "text": "45 V", "source": "curated", "score": 0.97}]

    monkeypatch.setattr(qa, "retrieve", fake_retrieve)
    assert tools._retrieve("lm2596_buck", "max input?", 4)[0]["score"] == 0.97
    assert seen == {"component_id": "lm2596_buck", "top_k": 4}
