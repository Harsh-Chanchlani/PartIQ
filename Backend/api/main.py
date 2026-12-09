"""
PartIQ API.

Run:  uvicorn Backend.api.main:app --reload --port 8000
Docs: http://localhost:8000/docs
"""

import logging
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from Backend import services
from Backend.config import settings
from Backend.generation.llm_provider import LLMError
from Backend.generation.rag import answer
from Backend.Ingestion.pipeline import delete_document, ingest_pdf

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="PartIQ API", version="0.1.0")


class Turn(BaseModel):
    role: str  # "user" | "assistant"
    content: str


class AskRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=2000)
    document_ids: list[str] | None = None
    history: list[Turn] | None = None


@app.get("/health")
def health():
    store = services.get("store")
    llm = services.get("llm")
    llm_info = llm.health_check() if hasattr(llm, "health_check") else {
        "status": "connected" if llm.ping() else "disconnected",
        "provider": settings.llm_provider,
        "configured_model": settings.llm_model,
        "latency_ms": None,
    }
    return {
        "status": "ok",
        "chunks_indexed": store.count(),
        "documents": len(services.get("registry").all()),
        "llm_provider": llm_info.get("provider", settings.llm_provider),
        "llm_model": llm_info.get("configured_model", settings.llm_model),
        "llm_reachable": llm_info.get("status") == "connected",
        "llm_status": llm_info.get("status"),
        "llm_latency_ms": llm_info.get("latency_ms"),
        "embed_model": settings.embed_model,
        "reranker": settings.rerank_model if settings.use_reranker else None,
    }


@app.get("/api/llm/health")
def llm_health():
    llm = services.get("llm")
    if hasattr(llm, "health_check"):
        return llm.health_check()
    reachable = llm.ping()
    return {
        "status": "connected" if reachable else "disconnected",
        "provider": settings.llm_provider,
        "configured_model": settings.llm_model,
        "available_models": [settings.llm_model] if reachable else [],
        "model_loaded": reachable,
        "latency_ms": None,
        "endpoint": None,  # never expose the base URL
        "max_context_tokens": settings.llm_max_context_tokens,
        "error": None if reachable else "LLM server is unreachable.",
    }


@app.get("/documents")
def list_documents():
    return services.get("registry").all()


@app.post("/documents")
async def upload_document(
    file: UploadFile = File(...),
    component: str | None = Form(None),
    manufacturer: str | None = Form(None),
):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Only PDF files are supported.")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp) / "upload.pdf"
        tmp_path.write_bytes(await file.read())
        try:
            record = await run_in_threadpool(
                ingest_pdf, tmp_path, file.filename, {"component": component, "manufacturer": manufacturer}
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return record


@app.delete("/documents/{document_id}")
def remove_document(document_id: str):
    if not delete_document(document_id):
        raise HTTPException(404, "Unknown document id")
    return {"deleted": document_id}


@app.get("/documents/{document_id}/pdf")
def get_pdf(document_id: str):
    path = settings.uploads_dir / f"{document_id}.pdf"
    record = services.get("registry").get(document_id)
    if not path.exists() or record is None:
        raise HTTPException(404, "Unknown document id")
    return FileResponse(path, media_type="application/pdf", filename=record["filename"], content_disposition_type="inline")


@app.post("/ask")
async def ask(request: AskRequest):
    history = [t.model_dump() for t in request.history] if request.history else None
    try:
        return await run_in_threadpool(answer, request.question, request.document_ids, history)
    except LLMError as exc:
        logging.warning("ask failed (%s): %s", type(exc).__name__, exc)
        raise HTTPException(exc.status_code, str(exc)) from exc
    except Exception as exc:
        logging.exception("ask failed")
        raise HTTPException(503, f"Answer generation failed: {exc}") from exc
