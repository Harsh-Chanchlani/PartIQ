"""
ProtoPilot API.

Run from the project root:  uvicorn Backend.app.main:app --port 8002 --reload
(port 8000 is the vLLM SSH tunnel, 8001 the old PartIQ API).

Every error response is {"error_code", "message"}; no stack traces, URLs or keys.
"""

import io
import json
import logging
import re
import zipfile
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from Backend.app.bom import export_csv
from Backend.app.catalogue import default_catalogue, overlay_path
from Backend.app.config import get_settings
from Backend.app.design.decompose import clarification, design_from_chat
from Backend.app.inventory import InventoryError, suggest_from_inventory
from Backend.app.llm import LLMClient, LLMError, get_llm
from Backend.app.pipeline import PipelineError, generate
from Backend.app.project.api import get_service
from Backend.app.project.api import router as projects_router
from Backend.app.project.service import ServiceError
from Backend.app.uploads.api import get_datasheet_service
from Backend.app.uploads.service import DatasheetService
from Backend.app.uploads.api import router as datasheets_router
from Backend.app.requirements import extract_requirements
from Backend.app.schemas import (
    BomLine,
    Component,
    ComponentSummary,
    GenerateResponse,
    ProjectSuggestion,
    ProjectType,
    Requirements,
)

log = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(_: FastAPI):
    get_service()  # opens DATABASE_URL and creates the tables (metadata.create_all) at startup
    get_datasheet_service()  # marks uploads left in progress by a previous run as FAILED / INTERRUPTED
    from Backend.app.uploads.registry import get_registry

    get_registry().sync_in_background()  # datasheet registry: curated PDFs + uploads, chunk counts from Qdrant
    get_llm().probe_in_background()  # live mode: log json_schema / tool-call / reasoning support
    from Backend.app.design.tools import preload_in_background

    preload_in_background()  # BGE-M3 + Qdrant + reranker, so the first datasheet lookup does not time out
    yield


app = FastAPI(title="ProtoPilot API", version="0.3.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── errors ───────────────────────────────────────────────────────────────────
class APIError(Exception):
    def __init__(self, status_code: int, error_code: str, message: str):
        self.status_code, self.error_code, self.message = status_code, error_code, message


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error_code": code, "message": message})


@app.exception_handler(APIError)
async def _api_error(_: Request, exc: APIError):
    return _error(exc.status_code, exc.error_code, exc.message)


@app.exception_handler(ServiceError)
async def _service_error(_: Request, exc: ServiceError):
    extra = getattr(exc, "extra", None) or {}
    return JSONResponse(status_code=exc.status_code,
                        content={"error_code": exc.error_code, "message": exc.message, **extra})


@app.exception_handler(PipelineError)
async def _pipeline_error(_: Request, exc: PipelineError):
    return _error(exc.status_code, exc.error_code, exc.message)


@app.exception_handler(RequestValidationError)
async def _validation_error(_: Request, exc: RequestValidationError):
    problems = "; ".join(f"{'.'.join(str(p) for p in e['loc'][1:]) or 'body'}: {e['msg']}" for e in exc.errors()[:5])
    return _error(422, "invalid_request", problems or "invalid request")


@app.exception_handler(HTTPException)
async def _http_error(_: Request, exc: HTTPException):
    codes = {404: "not_found", 405: "method_not_allowed"}
    return _error(exc.status_code, codes.get(exc.status_code, "http_error"), str(exc.detail))


@app.exception_handler(Exception)
async def _unexpected(_: Request, exc: Exception):
    log.exception("unhandled error")  # full detail stays in the server log only
    return _error(500, "internal_error", "Something went wrong while generating the project. Please try again.")


def llm_unavailable() -> APIError:
    return APIError(502, "llm_unavailable", "Could not understand the request right now. Please try again.")


# ── health ───────────────────────────────────────────────────────────────────
@app.get("/api/health")
def health() -> dict:
    """Liveness check for the API process itself."""
    return {"status": "ok", "llm_mode": get_settings().llm_mode}


@app.get("/api/ai/health")
def ai_health(llm: LLMClient = Depends(get_llm)) -> dict:
    """LLM reachability: `{mode, ok, model, error}` (never the URL or key)."""
    return llm.health()


# ── chat and generation ──────────────────────────────────────────────────────
class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=40)


class ChatResponse(BaseModel):
    requirements: Requirements
    questions: list[str]  # non-empty → the UI asks these and does not generate yet


class GenerateRequest(BaseModel):
    requirements: Requirements


async def _extract(request: ChatRequest, llm: LLMClient) -> Requirements:
    history = [turn.model_dump() for turn in request.history]
    try:
        return await run_in_threadpool(extract_requirements, request.message, history, llm)
    except LLMError as exc:
        log.warning("requirements extraction failed: %s", exc)
        raise llm_unavailable() from exc


@app.post("/api/chat", response_model=ChatResponse)
async def chat(request: ChatRequest, llm: LLMClient = Depends(get_llm)) -> ChatResponse:
    """Extract requirements from the latest message and the conversation so far."""
    req = await _extract(request, llm)
    return ChatResponse(requirements=req, questions=req.missing_questions)


@app.post("/api/generate", response_model=GenerateResponse)
async def generate_project(request: GenerateRequest, llm: LLMClient = Depends(get_llm)) -> GenerateResponse:
    """Run the full pipeline for already-confirmed requirements."""
    return await run_in_threadpool(generate, request.requirements, llm)


@app.post("/api/generate/from-chat")
async def generate_from_chat(request: ChatRequest, llm: LLMClient = Depends(get_llm)) -> dict[str, Any]:
    """Chat → requirements; returns {requirements, questions} if anything is missing, else the full result."""
    req = await _extract(request, llm)
    if req.missing_questions:
        return {"requirements": req.model_dump(), "questions": req.missing_questions}
    result = await run_in_threadpool(generate, req, llm)
    return result.model_dump()


@app.post("/api/design/from-chat")
async def design_chat(request: ChatRequest, llm: LLMClient = Depends(get_llm)) -> dict[str, Any]:
    """NextGen chat: decompose into capabilities, then a verified template (Mode A) or a dynamic design (Mode B).

    While questions are open: {status: NEEDS_CLARIFICATION, questions, decomposition}. Otherwise the full
    result with `mode`, `design`, `unsupported` and (Mode B) `firmware_note`.
    """
    history = [turn.model_dump() for turn in request.history]
    try:
        dec, result = await run_in_threadpool(design_from_chat, request.message, history, llm)
    except LLMError as exc:
        log.warning("decomposition failed: %s", exc)
        raise llm_unavailable() from exc
    return clarification(dec) if result is None else result.model_dump(mode="json")


# ── catalogue ────────────────────────────────────────────────────────────────
@app.get("/api/components", response_model=list[Component])
def components() -> list[Component]:
    """The curated catalogue, for the frontend's parts picker."""
    return default_catalogue().all()


@app.get("/api/catalogue/status")
def catalogue_status() -> dict:
    """Catalogue size and whether the DEMO overlay (test parts, CATALOGUE_OVERLAY) is active."""
    parts = default_catalogue().all()
    return {"components": len(parts), "with_capabilities": sum(bool(c.capabilities) for c in parts),
            "demo_overlay": overlay_path() is not None}


@app.get("/api/components/tree", response_model=dict[str, dict[str, dict[str, list[ComponentSummary]]]])
def components_tree(uploads: DatasheetService = Depends(get_datasheet_service)) -> dict:
    """category → subcategory → family → parts (Tier A and B; Tier B flagged partial_data).

    Parts created from uploaded datasheets are merged in as Tier B, labelled "uploaded — unreviewed".
    """
    return default_catalogue().tree(extra=uploads.uploaded_components())


@app.get("/api/components/search", response_model=list[ComponentSummary])
def components_search(q: str = Query(min_length=1, max_length=100),
                      uploads: DatasheetService = Depends(get_datasheet_service)) -> list[ComponentSummary]:
    """Parts whose name, part number or family contain every word of `q` (Tier A first, then Tier B).

    Uploaded parts are included as Tier B, labelled "uploaded — unreviewed".
    """
    return default_catalogue().search(q, extra=uploads.uploaded_components())


class InventoryRequest(BaseModel):
    component_ids: list[str] = Field(max_length=100)


@app.post("/api/suggest-from-inventory", response_model=list[ProjectSuggestion])
def suggest(request: InventoryRequest) -> list[ProjectSuggestion]:
    """Projects buildable from owned parts, fewest missing roles first. Pure Python, no LLM."""
    try:
        return suggest_from_inventory(request.component_ids)
    except InventoryError as exc:
        raise APIError(422, "invalid_request", str(exc)) from exc


# ── exports ──────────────────────────────────────────────────────────────────
class BomExportRequest(BaseModel):
    bom: list[BomLine]
    bom_total_inr: float | None = None
    bom_partial: bool = False


class FirmwareExportRequest(BaseModel):
    project_type: ProjectType
    firmware: dict[str, str]
    wokwi_diagram: dict[str, Any] = Field(default_factory=dict)


SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


@app.post("/api/export/bom.csv")
def export_bom(request: BomExportRequest) -> Response:
    """The BOM as a CSV download."""
    csv_text = export_csv(request.bom, request.bom_total_inr, request.bom_partial)
    return Response(csv_text, media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="bom.csv"'})


@app.post("/api/export/firmware.zip")
def export_firmware(request: FirmwareExportRequest) -> Response:
    """<project>/<project>.ino + README.md + diagram.json, ready for the Arduino IDE and wokwi.com."""
    if "sketch.ino" not in request.firmware:
        raise APIError(422, "invalid_request", "firmware must contain sketch.ino")
    bad = [name for name in request.firmware if not SAFE_NAME.match(name) or name.startswith(".")]
    if bad:
        raise APIError(422, "invalid_request", f"unsafe file names: {bad}")
    folder = request.project_type
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in request.firmware.items():
            zf.writestr(f"{folder}/{folder}.ino" if name == "sketch.ino" else f"{folder}/{name}", content)
        if request.wokwi_diagram:
            zf.writestr(f"{folder}/diagram.json", json.dumps(request.wokwi_diagram, indent=2))
    return Response(buffer.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{folder}.zip"'})


app.include_router(projects_router)  # /api/projects…, /api/artifacts/{id}/download
app.include_router(datasheets_router)  # /api/datasheets… (uploads into the RAG pipeline)
