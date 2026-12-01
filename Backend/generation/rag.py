"""
Question answering: (condense) → retrieve → rerank → generate → cite.
"""

import logging
import re

from Backend import services
from Backend.config import settings
from Backend.generation.llm_provider import (
    LLMAuthError,
    LLMConnectionError,
    LLMModelNotFoundError,
    LLMTimeoutError,
)
from Backend.generation.prompts import answer_messages, condense_messages, fit_passages_to_budget

log = logging.getLogger(__name__)

_CITATION = re.compile(r"\[S(\d+)\]")


def retrieve(query: str, document_ids: list[str] | None = None, top_k: int | None = None) -> list[dict]:
    top_k = top_k or settings.top_k_context
    query_vector = services.get("embedder").embed([query])[0]
    candidates = services.get("store").search(query_vector, settings.top_k_retrieve, document_ids)
    reranker = services.get("reranker")
    if reranker is not None:
        return reranker.rerank(query, candidates, top_k)
    return candidates[:top_k]


def answer(question: str, document_ids: list[str] | None = None, history: list[dict] | None = None) -> dict:
    llm = services.get("llm")

    search_query = question
    if history:
        try:
            search_query = llm.chat(condense_messages(history, question), max_tokens=120) or question
        except (LLMConnectionError, LLMAuthError, LLMTimeoutError, LLMModelNotFoundError):
            raise
        except Exception as exc:
            log.warning("Query rewrite failed, using raw question: %s", exc)

    passages = retrieve(search_query, document_ids)
    if not passages:
        return {
            "answer": "No documents are indexed yet (or none match the selected filter). Upload a datasheet first.",
            "status": "insufficient",
            "missing": "documents",
            "search_query": search_query,
            "sources": [],
            "cited": [],
            "llm": {
                "provider": getattr(llm, "provider_name", settings.llm_provider),
                "model": getattr(llm, "model", settings.llm_model),
                "latency_ms": getattr(llm, "last_latency_ms", None),
                "usage": getattr(llm, "last_usage", None),
            },
        }

    passages = fit_passages_to_budget(
        question,
        passages,
        max_context_tokens=settings.llm_max_context_tokens,
        max_output_tokens=settings.llm_max_tokens,
    )

    raw = llm.chat_json(answer_messages(question, passages))
    if raw is None:  # model ignored JSON mode → retry once as plain text
        raw = {"answer": llm.chat(answer_messages(question, passages)), "status": "answered", "missing": ""}

    text = str(raw.get("answer", "")).strip()
    status = raw.get("status") if raw.get("status") in {"answered", "partial", "insufficient"} else "answered"
    cited = sorted({int(n) for n in _CITATION.findall(text) if 1 <= int(n) <= len(passages)})

    sources = [
        {
            "id": f"S{i}",
            "document_id": p["document_id"],
            "filename": p["filename"],
            "page": p["page"],
            "section": p.get("section"),
            "component": p.get("component"),
            "is_table": p.get("is_table", False),
            "text": p["text"],
            "vector_score": p.get("score"),
            "rerank_score": p.get("rerank_score"),
            "cited": i in cited,
        }
        for i, p in enumerate(passages, start=1)
    ]
    return {
        "answer": text,
        "status": status,
        "missing": raw.get("missing") or "",
        "search_query": search_query,
        "sources": sources,
        "cited": [f"S{i}" for i in cited],
        "llm": {
            "provider": getattr(llm, "provider_name", settings.llm_provider),
            "model": getattr(llm, "model", settings.llm_model),
            "latency_ms": getattr(llm, "last_latency_ms", None),
            "usage": getattr(llm, "last_usage", None),
        },
    }
