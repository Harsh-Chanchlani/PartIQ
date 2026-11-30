"""
Lazily-built shared components (models are loaded once, on first use).

Tests and scripts can swap any of them with `override(...)`, e.g. a fake LLM.
"""

import atexit
from functools import lru_cache

from Backend.config import settings


@lru_cache
def get_embedder():
    from Backend.Ingestion.embedder import Embedder

    return Embedder(settings.embed_model, settings.embed_device, settings.embed_batch_size, settings.hf_offline)


@lru_cache
def get_reranker():
    if not settings.use_reranker:
        return None
    from Backend.retrieval.reranker import Reranker

    return Reranker(settings.rerank_model, settings.embed_device, settings.hf_offline)


@lru_cache
def get_store():
    from Backend.retrieval.vector_store import VectorStore

    store = VectorStore(settings.collection, url=settings.qdrant_url, path=settings.qdrant_path)
    # Close the Qdrant connection cleanly when the process exits, before Python's
    # GC tears down the import system — prevents the "sys.meta_path is None" error.
    atexit.register(store.close)
    return store


@lru_cache
def get_llm():
    from Backend.generation.llm_client import LLMClient

    return LLMClient(
        settings.llm_base_url,
        settings.llm_model,
        settings.llm_api_key,
        settings.llm_temperature,
        settings.llm_max_tokens,
        settings.llm_timeout,
    )


@lru_cache
def get_registry():
    from Backend.registry import DocumentRegistry

    return DocumentRegistry(settings.registry_path)


_FACTORIES = {
    "embedder": get_embedder,
    "reranker": get_reranker,
    "store": get_store,
    "llm": get_llm,
    "registry": get_registry,
}
_overrides: dict = {}


def override(**components) -> None:
    """override(llm=FakeLLM(), embedder=FakeEmbedder(), ...)"""
    _overrides.update(components)


def reset_overrides() -> None:
    _overrides.clear()


def get(name: str):
    if name in _overrides:
        return _overrides[name]
    return _FACTORIES[name]()
