"""
Datasheet citations: semantic search over ingested datasheets, filtered by component.

Citations only *support* choices made from components.json; they never supply
specs. Passages from user-uploaded datasheets come back with source="upload"
(unreviewed) so the UI can label them. Any failure (Qdrant down, model missing, nothing indexed) returns [] so
the pipeline keeps going without citations.
"""

import logging
import re
import threading

from qdrant_client import QdrantClient, models

from Backend.app.config import get_settings
from Backend.app.schemas import Citation

log = logging.getLogger(__name__)

_lock = threading.Lock()
_client: QdrantClient | None = None
_embedder = None


def get_qdrant_client() -> QdrantClient:
    """Shared Qdrant client: server if QDRANT_URL is set, else embedded at QDRANT_PATH."""
    global _client
    with _lock:
        if _client is None:
            s = get_settings()
            if s.qdrant_url:
                _client = QdrantClient(url=s.qdrant_url, timeout=int(s.qdrant_timeout_seconds))
            elif s.qdrant_path:
                _client = QdrantClient(path=s.qdrant_path)  # one process at a time
            else:
                raise RuntimeError("Set QDRANT_URL or QDRANT_PATH")
        return _client


def get_embedder():
    """Shared BGE-M3 embedder (PartIQ's `Embedder`), loaded on first use."""
    global _embedder
    with _lock:
        if _embedder is None:
            from Backend.Ingestion.embedder import Embedder

            s = get_settings()
            _embedder = Embedder(s.embed_model, s.embed_device, s.embed_batch_size,
                                 local_files_only=s.embed_local_files_only)
        return _embedder


def reset_singletons() -> None:
    """Close and forget the cached client/embedder (tests, or after config changes)."""
    global _client, _embedder
    with _lock:
        if _client is not None:
            try:
                _client.close()
            except Exception:  # closing is best-effort
                pass
        _client, _embedder = None, None


def component_filter(component_id: str) -> models.Filter:
    return models.Filter(must=[models.FieldCondition(key="component_id", match=models.MatchValue(value=component_id))])


def _snippet(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def find_citation(component_id: str, query: str, top_k: int = 3) -> list[Citation]:
    """Top datasheet passages for `query` within one component's PDFs ([] on any failure)."""
    if not component_id or not query.strip() or top_k < 1:
        return []
    try:
        vector = get_embedder().embed([query])[0]
        response = get_qdrant_client().query_points(
            collection_name=get_settings().qdrant_collection,
            query=[float(x) for x in vector],
            query_filter=component_filter(component_id),
            limit=top_k * 2,  # head-room for de-duplicating pages
            with_payload=True,
        )
        citations, seen = [], set()
        for point in response.points:
            payload = point.payload or {}
            key = (payload.get("filename"), payload.get("page"))
            if not all(key) or key in seen or not payload.get("text"):
                continue
            seen.add(key)
            source = "upload" if payload.get("source") == "upload" else "curated"
            citations.append(Citation(file=key[0], page=int(key[1]), text_snippet=_snippet(payload["text"]), source=source))
            if len(citations) == top_k:
                break
        return citations
    except Exception as exc:  # never raise into the pipeline
        log.warning("find_citation(%s) failed: %s: %s", component_id, type(exc).__name__, exc)
        return []
