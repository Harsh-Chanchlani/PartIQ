"""
Datasheet upload routes (/api/datasheets…). Errors use {error_code, message}
(+ e.g. `suggestion` for a taken component id). Health endpoints never touch
Qdrant, so they keep working when it is down.
"""

import json
from datetime import datetime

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


class AskIn(BaseModel):
    component_id: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=2, max_length=1000)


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


@router.get("", response_model=list[DatasheetOut])
def list_datasheets(component_id: str | None = None,
                    service: DatasheetService = Depends(get_datasheet_service)) -> list[DatasheetOut]:
    return [DatasheetOut.of(r) for r in service.list_datasheets(component_id)]


@router.post("/ask")
def ask_datasheet(body: AskIn, llm: LLMClient = Depends(get_llm)) -> dict:
    """Answer a question from this component's indexed datasheets (passages as untrusted evidence)."""
    try:
        passages = qa.retrieve(body.component_id, body.question)
    except Exception as exc:
        raise UploadProblem(503, "VECTOR_DB_UNAVAILABLE", "Datasheet search is unavailable (Qdrant or the "
                            "embedding model is not ready).") from exc
    try:
        with served_scope():
            result = qa.answer(body.component_id, body.question, llm, passages)
            served = served_by()
        return {**result, "served_by": served} if served and isinstance(result, dict) else result
    except LLMError as exc:
        raise UploadProblem(503, "llm_unavailable", "The AI service is unavailable right now. Please try again.") from exc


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


@router.get("/{datasheet_id}", response_model=DatasheetOut)
def get_datasheet(datasheet_id: str, service: DatasheetService = Depends(get_datasheet_service)) -> DatasheetOut:
    return DatasheetOut.of(service.get(datasheet_id))


@router.delete("/{datasheet_id}", status_code=204)
def delete_datasheet(datasheet_id: str, service: DatasheetService = Depends(get_datasheet_service)) -> Response:
    service.delete(datasheet_id)
    return Response(status_code=204)


@router.post("/{datasheet_id}/retry", response_model=DatasheetOut, status_code=202)
def retry_datasheet(datasheet_id: str, service: DatasheetService = Depends(get_datasheet_service)) -> DatasheetOut:
    return DatasheetOut.of(service.retry(datasheet_id))
