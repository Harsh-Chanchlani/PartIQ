"""
Datasheet upload routes (/api/datasheets…). Errors use {error_code, message}
(+ e.g. `suggestion` for a taken component id). Health endpoints never touch
Qdrant, so they keep working when it is down.
"""

import json
import re
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError

from Backend.app.llm import LLMClient, LLMError, get_llm, served_by, served_scope
from Backend.app.project.api import get_service as get_project_service
from Backend.app.project.db import UploadedDatasheet
from Backend.app.uploads import qa
from Backend.app.uploads.service import DatasheetService, NewPart, UploadProblem

router = APIRouter(prefix="/api/datasheets", tags=["datasheets"])
_service: DatasheetService | None = None


def get_datasheet_service() -> DatasheetService:
    """Process-wide service on the projects database (FastAPI dependency); recovers interrupted uploads."""
    global _service
    if _service is None:
        projects = get_project_service()
        _service = DatasheetService(projects.sessions, projects.runtime_dir)
    return _service


class DatasheetOut(BaseModel):
    id: str
    datasheet_id: str
    component_id: str
    original_filename: str
    display_name: str
    doc_hash: str
    size_bytes: int
    page_count: int | None
    chunk_count: int | None
    status: str
    progress: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    completed_at: datetime | None
    duplicate: bool = False

    @classmethod
    def of(cls, row: UploadedDatasheet, duplicate: bool = False) -> "DatasheetOut":
        return cls(id=row.id, datasheet_id=row.id, component_id=row.component_id, original_filename=row.original_filename,
                   display_name=row.display_name, doc_hash=row.doc_hash, size_bytes=row.size_bytes,
                   page_count=row.page_count, chunk_count=row.chunk_count, status=row.status, progress=row.progress,
                   error_code=row.error_code, error_message=row.error_message, created_at=row.created_at,
                   completed_at=row.completed_at, duplicate=duplicate)


class HistoryTurn(BaseModel):
    question: str = Field(max_length=1000)
    answer: str | None = Field(default=None, max_length=4000)


class AskIn(BaseModel):
    """Ask datasheets. scope "selected" needs datasheet_ids and/or component_ids; "all" searches every datasheet.
    The older body {component_id, question} still works (= that component's datasheets)."""

    question: str = Field(min_length=2, max_length=1000)
    datasheet_ids: list[str] = Field(default_factory=list, max_length=50)
    component_ids: list[str] = Field(default_factory=list, max_length=50)
    scope: Literal["selected", "all"] = "selected"
    history: list[HistoryTurn] = Field(default_factory=list, max_length=20)
    component_id: str | None = Field(default=None, min_length=1, max_length=64)  # older single-component body


class ComponentRef(BaseModel):
    id: str
    name: str
    tier: str | None = None
    category: str | None = None


class RegistryOut(BaseModel):
    id: str
    datasheet_id: str
    file_name: str
    display_name: str  # = file_name (the name citations carry)
    title: str | None
    manufacturer: str | None
    part_number: str | None
    component_ids: list[str]
    component_id: str | None  # first linked component (older clients)
    components: list[ComponentRef] = []
    page_count: int | None
    chunk_count: int | None
    doc_hash: str
    source: str  # curated | uploaded
    status: str  # QUEUED | EXTRACTING | EMBEDDING | DONE | FAILED | NOT_INDEXED
    progress: int
    error_code: str | None = None
    error_message: str | None = None
    review_status: str
    created_at: datetime | None
    file_url: str


class RegistryPage(BaseModel):
    items: list[RegistryOut]
    total: int
    page: int
    page_size: int


def _registry(service: DatasheetService):
    from Backend.app.uploads.registry import get_registry

    return get_registry(service)


def _component_refs(ids: list[str], service: DatasheetService) -> list[ComponentRef]:
    uploaded = {u.id: u for u in service.uploaded_components()}
    refs = []
    for cid in ids:
        try:
            c = service.catalogue.get(cid)
            refs.append(ComponentRef(id=c.id, name=c.name, tier=c.tier, category=c.category))
        except KeyError:
            u = uploaded.get(cid)
            refs.append(ComponentRef(id=cid, name=u.name if u else cid, tier="B", category=u.category if u else None))
    return refs


def _entry_out(entry, service: DatasheetService, details: bool = False) -> RegistryOut:
    progress, error_code, error_message = (100 if entry.status == "DONE" else 0), None, None
    if entry.source == "uploaded":
        try:
            record = service.get(entry.id)
            progress, error_code, error_message = record.progress, record.error_code, record.error_message
        except Exception:  # deleted meanwhile
            pass
    ids = list(entry.component_ids or [])
    return RegistryOut(id=entry.id, datasheet_id=entry.id, file_name=entry.file_name, display_name=entry.file_name,
                       title=entry.title, manufacturer=entry.manufacturer, part_number=entry.part_number,
                       component_ids=ids, component_id=ids[0] if ids else None,
                       components=_component_refs(ids, service) if details else [], page_count=entry.page_count,
                       chunk_count=entry.chunk_count, doc_hash=entry.doc_hash, source=entry.source, status=entry.status,
                       progress=progress, error_code=error_code, error_message=error_message,
                       review_status=entry.review_status, created_at=entry.created_at,
                       file_url=f"/api/datasheets/{entry.id}/file")


def _snippet(text: str, limit: int = 300) -> str:
    """Readable display text for a passage: Markdown table syntax and HTML tags from the extractor removed
    (the evidence the model sees is unchanged)."""
    text = re.sub(r"<br\s*/?>|</?(sup|sub|b|i|em|strong)>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\|\s*:?-{3,}:?\s*(?=\|)", "|", text)  # table separator rows
    text = re.sub(r"\|+", " | ", text)
    text = re.sub(r"(\s*\|\s*){2,}", " | ", text)
    text = re.sub(r"\s+", " ", text).strip(" |")
    return text[:limit]


def _lookup(datasheet_id: str, service: DatasheetService):
    from Backend.app.uploads.registry import RegistryError

    try:
        return _registry(service).get(datasheet_id)
    except RegistryError as exc:
        raise UploadProblem(exc.status_code, exc.error_code, exc.message) from exc


def _read_limited(file: UploadFile, limit: int) -> bytes:
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise UploadProblem(413, "FILE_TOO_LARGE", f"The file is larger than {limit // (1024 * 1024)} MB.")
    return data


@router.post("", response_model=DatasheetOut, status_code=202)
def upload_datasheet(file: UploadFile = File(...), component_id: str | None = Form(None),
                     new_part: str | None = Form(None),
                     service: DatasheetService = Depends(get_datasheet_service)):
    """Upload a PDF for an existing component (component_id) or a new Tier B part (new_part JSON).

    202 + record when queued; 200 + the existing record (duplicate=true) when the same file was uploaded before.
    """
    part = None
    if new_part:
        try:
            part = NewPart.model_validate(json.loads(new_part))
        except (ValueError, ValidationError) as exc:
            raise UploadProblem(422, "invalid_request", f"new_part is not valid: {exc}") from exc
    data = _read_limited(file, service.max_bytes)
    record, created = service.upload(data, file.filename, component_id or None, part)
    body = DatasheetOut.of(record, duplicate=not created)
    return body if created else JSONResponse(status_code=200, content=body.model_dump(mode="json"))


@router.get("", response_model=RegistryPage)
def list_datasheets(q: str | None = None, component_id: str | None = None, source: str | None = None,
                    status: str | None = None, manufacturer: str | None = None, page: int = 1, page_size: int = 50,
                    service: DatasheetService = Depends(get_datasheet_service)) -> RegistryPage:
    """Every registered datasheet (curated and uploaded), searchable and paginated."""
    page_size = min(max(page_size, 1), 200)
    rows, total = _registry(service).list(q, component_id, source, status, manufacturer, page, page_size)
    return RegistryPage(items=[_entry_out(r, service) for r in rows], total=total, page=max(page, 1), page_size=page_size)


@router.post("/ask")
def ask_datasheets(body: AskIn, llm: LLMClient = Depends(get_llm),
                   service: DatasheetService = Depends(get_datasheet_service)) -> dict:
    """Answer from the selected datasheets (or all) using only retrieved passages (untrusted evidence).

    {answer, citations: [{datasheet_id, file_name, page, snippet, cited}], served_by, no_answer, llm_offline,
    status, sources}. Nothing relevant → no_answer with a plain message. HPC offline → the passages with an
    "HPC model offline" note. Answers never change catalogue specs."""
    component_ids = list(body.component_ids) + ([body.component_id] if body.component_id else [])
    entries = [_lookup(i, service) for i in body.datasheet_ids]
    if body.scope == "selected" and not entries and not component_ids:
        raise UploadProblem(422, "invalid_request", "Select at least one datasheet or component, or use scope 'all'.")
    try:
        with served_scope():
            result = qa.ask_scoped(body.question, [e.doc_hash for e in entries], component_ids, body.scope,
                                   [h.model_dump() for h in body.history], llm)
            served = served_by()
    except LLMError as exc:  # ask_scoped turns an offline LLM into passages; this is a configuration error
        raise UploadProblem(503, "llm_unavailable", "The HPC model is offline. Please try again.") from exc
    except Exception as exc:
        raise UploadProblem(503, "VECTOR_DB_UNAVAILABLE", "Datasheet search is unavailable (Qdrant or the "
                            "embedding model is not ready).") from exc
    by_hash = _registry(service).by_hashes()
    by_name = {e.file_name: e for e in by_hash.values()}
    citations = []
    for p in result["passages"]:
        entry = by_hash.get(p.get("doc_hash") or "") or by_name.get(p["file"])
        citations.append({"id": p.get("id"), "datasheet_id": entry.id if entry else None, "file_name": p["file"],
                          "page": p["page"], "snippet": _snippet(p["text"]),
                          "cited": bool(p.get("cited")), "source": p["source"], "score": p.get("score")})
    return {"answer": result["answer"], "citations": citations,
            "served_by": None if result["llm_offline"] else served, "no_answer": result["no_answer"],
            "llm_offline": result["llm_offline"], "status": result["status"], "sources": result["passages"]}


@router.get("/files/{filename}")
def datasheet_file(filename: str, service: DatasheetService = Depends(get_datasheet_service)) -> FileResponse:
    """A cited datasheet PDF by the file name used in citations (curated or uploaded), shown inline.
    Link to a page with `#page=N`. Only plain *.pdf names; never a path."""
    from Backend.app.config import get_settings

    if "/" in filename or "\\" in filename or filename.startswith(".") or not filename.lower().endswith(".pdf"):
        raise UploadProblem(404, "not_found", "No such datasheet file.")
    curated = (get_settings().data_dir / "datasheets" / filename).resolve()
    if curated.is_file() and curated.parent == (get_settings().data_dir / "datasheets").resolve():
        return FileResponse(curated, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{filename}"'})
    path = service.file_for_label(filename)
    if path is None:
        raise UploadProblem(404, "not_found", "No such datasheet file.")
    return FileResponse(path, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{filename}"'})


@router.get("/{datasheet_id}", response_model=RegistryOut)
def get_datasheet(datasheet_id: str, service: DatasheetService = Depends(get_datasheet_service)) -> RegistryOut:
    """Metadata, linked components and (uploads) indexing progress."""
    return _entry_out(_lookup(datasheet_id, service), service, details=True)


@router.get("/{datasheet_id}/status")
def datasheet_status(datasheet_id: str, service: DatasheetService = Depends(get_datasheet_service)) -> dict:
    """Indexing progress: {id, status, progress, error_code, error_message, page_count, chunk_count}."""
    out = _entry_out(_lookup(datasheet_id, service), service)
    return {k: getattr(out, k) for k in ("id", "status", "progress", "error_code", "error_message", "page_count",
                                          "chunk_count")}


@router.get("/{datasheet_id}/file")
def datasheet_pdf(datasheet_id: str, service: DatasheetService = Depends(get_datasheet_service)) -> FileResponse:
    """The registered PDF, shown inline. Only registry entries resolve to a file (never a user-supplied path)."""
    from Backend.app.uploads.registry import RegistryError

    entry = _lookup(datasheet_id, service)
    try:
        path = _registry(service).path(entry)
    except RegistryError as exc:
        raise UploadProblem(exc.status_code, exc.error_code, exc.message) from exc
    return FileResponse(path, media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{entry.file_name}"'})


@router.get("/{datasheet_id}/pages/{page}.png")
def datasheet_page_image(datasheet_id: str, page: int, dpi: int = 110,
                         service: DatasheetService = Depends(get_datasheet_service)) -> FileResponse:
    """One page rendered as PNG (PyMuPDF), cached in <runtime_dir>/page_cache/."""
    from Backend.app.uploads.registry import RegistryError

    entry = _lookup(datasheet_id, service)
    try:
        path = _registry(service).page_png(entry, page, dpi)
    except RegistryError as exc:
        raise UploadProblem(exc.status_code, exc.error_code, exc.message) from exc
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@router.delete("/{datasheet_id}", status_code=204)
def delete_datasheet(datasheet_id: str, service: DatasheetService = Depends(get_datasheet_service)) -> Response:
    """Uploaded datasheets only; curated ones are managed through the workbook and datasheet_map.json."""
    entry = _lookup(datasheet_id, service)
    if entry.source == "curated":
        raise UploadProblem(403, "CURATED_READ_ONLY", "Curated datasheets are managed through the component "
                            "workbook and datasheet_map.json; they cannot be deleted here.")
    service.delete(datasheet_id)
    _registry(service).sync_uploads()
    return Response(status_code=204)


@router.post("/{datasheet_id}/retry", response_model=DatasheetOut, status_code=202)
def retry_datasheet(datasheet_id: str, service: DatasheetService = Depends(get_datasheet_service)) -> DatasheetOut:
    return DatasheetOut.of(service.retry(datasheet_id))
