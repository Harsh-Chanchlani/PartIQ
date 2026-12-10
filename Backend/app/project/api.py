"""
Project routes (/api/projects…, /api/artifacts/{id}/download). Generation runs
synchronously. Errors use the app's {error_code, message} format: 404 for
unknown or deleted ids, 409 for restoring a failed version, 503 llm_unavailable
when Qwen is down (nothing is stored). Server file paths are never returned.
"""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from Backend.app import cancel
from Backend.app.config import get_settings
from Backend.app.llm import LLMClient, get_llm
from Backend.app.project.db import Artifact, Message, Project, ProjectVersion, make_engine, session_factory
from Backend.app.project.modify import ChangeImpact
from Backend.app.project.service import Outcome, ProjectService, ServiceError
from Backend.app.schemas import GenerateResponse

router = APIRouter(prefix="/api", tags=["projects"])
_service: ProjectService | None = None


def get_service() -> ProjectService:
    """Process-wide service on DATABASE_URL (tables created on first use; FastAPI dependency)."""
    global _service
    if _service is None:
        settings = get_settings()
        _service = ProjectService(session_factory(make_engine(settings.resolved_database_url())),
                                  settings.resolved_runtime_dir())
    return _service


# ── response models ──────────────────────────────────────────────────────────
class ProjectOut(BaseModel):
    id: str
    name: str
    description: str
    mode: str | None
    current_version_id: str | None
    current_version_number: int | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, p: Project, service: ProjectService | None = None) -> "ProjectOut":
        number = service.version_numbers([p.current_version_id]).get(p.current_version_id) if service else None
        return cls(id=p.id, name=p.name, description=p.description, mode=p.mode,
                   current_version_id=p.current_version_id, current_version_number=number,
                   created_at=p.created_at, updated_at=p.updated_at)


class ArtifactOut(BaseModel):
    id: str
    artifact_type: str
    status: str
    reused: bool
    input_hash: str | None
    content_hash: str | None
    generator_version: str
    error: str | None
    created_at: datetime
    download_url: str | None

    @classmethod
    def of(cls, a: Artifact) -> "ArtifactOut":
        return cls(id=a.id, artifact_type=a.artifact_type, status=a.status, reused=a.reused, input_hash=a.input_hash,
                   content_hash=a.content_hash, generator_version=a.generator_version, error=a.error,
                   created_at=a.created_at,
                   download_url=f"/api/artifacts/{a.id}/download" if a.storage_path else None)


class VersionOut(BaseModel):
    id: str
    version_number: int
    parent_version_id: str | None
    change_summary: str
    status: str  # CURRENT | SUPERSEDED | FAILED
    created_at: datetime
    requirements: dict[str, Any] | None = None
    design: dict[str, Any] | None = None
    artifacts: list[ArtifactOut] = Field(default_factory=list)
    result: GenerateResponse | None = None

    @classmethod
    def of(cls, v: ProjectVersion, artifacts: list[Artifact], current_id: str | None, detail: bool = False,
           service: ProjectService | None = None) -> "VersionOut":
        status = "FAILED" if ProjectService.is_failed(artifacts) else "CURRENT" if v.id == current_id else "SUPERSEDED"
        out = cls(id=v.id, version_number=v.version_number, parent_version_id=v.parent_version_id,
                  change_summary=v.change_summary, status=status, created_at=v.created_at)
        if detail:
            out.requirements, out.design = v.requirements, v.design
            out.artifacts = [ArtifactOut.of(a) for a in artifacts]
            out.result = service.result_of(v, artifacts) if service else None
        return out


class MessageOut(BaseModel):
    id: str
    role: str
    content: str
    structured_data: Any = None
    created_at: datetime

    @classmethod
    def of(cls, m: Message) -> "MessageOut":
        return cls(id=m.id, role=m.role, content=m.content, structured_data=m.structured_data, created_at=m.created_at)


class OutcomeOut(BaseModel):
    """Result of POST /api/projects and POST /api/projects/{id}/messages."""

    status: str  # UPDATED | NEEDS_CLARIFICATION | FAILED | ANSWERED (no new version)
    project: ProjectOut
    version: VersionOut | None = None
    question: str | None = None
    impact: ChangeImpact | None = None
    error: dict | None = None
    reply: str | None = None  # the assistant's reply text (design agent)
    next_actions: list[dict] = Field(default_factory=list)  # follow-up buttons {label, message, kind}
    intent: str | None = None
    trace: list[dict] = Field(default_factory=list)  # lookups the model made ("How I decided"), with citations
    served_by: dict | None = None  # which LLM answered: {provider: primary|nvidia|grok|groq|mock, ...}

    @classmethod
    def of(cls, o: Outcome, service: ProjectService) -> "OutcomeOut":
        version = None
        if o.version is not None:
            _, v, artifacts = service.version(o.project.id, o.version.id)
            project, _, _ = service.get(o.project.id)
            version = VersionOut.of(v, artifacts, project.current_version_id, detail=True, service=service)
        return cls(status=o.status, project=ProjectOut.of(service.get(o.project.id)[0], service), version=version,
                   question=o.question, impact=o.impact, error=o.error, reply=o.reply,
                   next_actions=o.next_actions, intent=o.intent, trace=o.trace, served_by=o.served_by)


class ProjectDetail(BaseModel):
    project: ProjectOut
    version: VersionOut | None


class MessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class RenameIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class RequestCancelled(ServiceError):
    status_code, error_code = 409, "cancelled"


def _run(request_id: str | None, work):
    """Run a long request under its X-Request-Id so POST /api/requests/{id}/cancel can stop it."""
    with cancel.scope(request_id):
        try:
            return work()
        except cancel.Cancelled:
            raise RequestCancelled("Stopped. Nothing was saved.") from None


# ── routes ───────────────────────────────────────────────────────────────────
@router.post("/requests/{request_id}/cancel", status_code=202)
def cancel_request(request_id: str) -> dict:
    """Stop a running create / message request (sent by the UI's Stop button). Takes effect at its next step."""
    if not cancel.valid(request_id):
        raise RequestCancelled("Invalid request id.") from None
    cancel.cancel(request_id)
    return {"cancelled": True}


@router.post("/projects", response_model=OutcomeOut, status_code=201)
def create_project(body: MessageIn, llm: LLMClient = Depends(get_llm),
                   service: ProjectService = Depends(get_service),
                   x_request_id: str | None = Header(default=None)) -> OutcomeOut:
    """Create a project from a description and store version 1 (or ask questions first)."""
    return _run(x_request_id, lambda: OutcomeOut.of(service.create(body.message, llm), service))


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(service: ProjectService = Depends(get_service)) -> list[ProjectOut]:
    projects = service.list_projects()
    numbers = service.version_numbers([p.current_version_id for p in projects])
    return [ProjectOut.of(p).model_copy(update={"current_version_number": numbers.get(p.current_version_id)})
            for p in projects]


@router.get("/projects/{project_id}", response_model=ProjectDetail)
def get_project(project_id: str, service: ProjectService = Depends(get_service)) -> ProjectDetail:
    """The project with its current version, artifacts and full result."""
    project, current, artifacts = service.get(project_id)
    version = VersionOut.of(current, artifacts, project.current_version_id, detail=True, service=service) if current else None
    return ProjectDetail(project=ProjectOut.of(project, service), version=version)


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def rename_project(project_id: str, body: RenameIn, service: ProjectService = Depends(get_service)) -> ProjectOut:
    """Rename the project (metadata only: no new version)."""
    return ProjectOut.of(service.rename(project_id, body.name), service)


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: str, service: ProjectService = Depends(get_service)) -> Response:
    """Soft delete: the project disappears from every route; nothing is erased."""
    service.delete(project_id)
    return Response(status_code=204)


@router.post("/projects/{project_id}/messages", response_model=OutcomeOut)
def post_message(project_id: str, body: MessageIn, llm: LLMClient = Depends(get_llm),
                 service: ProjectService = Depends(get_service),
                 x_request_id: str | None = Header(default=None)) -> OutcomeOut:
    """Change the design by chat: returns the ChangeImpact and the new version, or a question."""
    return _run(x_request_id, lambda: OutcomeOut.of(service.post_message(project_id, body.message, llm), service))


@router.get("/projects/{project_id}/messages", response_model=list[MessageOut])
def list_messages(project_id: str, service: ProjectService = Depends(get_service)) -> list[MessageOut]:
    return [MessageOut.of(m) for m in service.messages(project_id)]


@router.get("/projects/{project_id}/versions", response_model=list[VersionOut])
def list_versions(project_id: str, service: ProjectService = Depends(get_service)) -> list[VersionOut]:
    project, _, _ = service.get(project_id)
    return [VersionOut.of(v, a, project.current_version_id) for v, a in service.versions(project_id)]


@router.get("/projects/{project_id}/versions/{version_id}", response_model=VersionOut)
def get_version(project_id: str, version_id: str, service: ProjectService = Depends(get_service)) -> VersionOut:
    project, version, artifacts = service.version(project_id, version_id)
    return VersionOut.of(version, artifacts, project.current_version_id, detail=True, service=service)


@router.get("/projects/{project_id}/versions/{version_id}/architecture")
def get_architecture(project_id: str, version_id: str, service: ProjectService = Depends(get_service)) -> dict:
    """Architecture-tab views of a version: {block_diagram, power_tree, pin_view} (deterministic, no LLM)."""
    return service.architecture(project_id, version_id)


@router.post("/projects/{project_id}/versions/{version_id}/restore", response_model=VersionOut, status_code=201)
def restore_version(project_id: str, version_id: str, service: ProjectService = Depends(get_service)) -> VersionOut:
    """Create a NEW version copied from `version_id`; later versions are kept."""
    new = service.restore(project_id, version_id)
    return get_version(project_id, new.id, service)


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: str, service: ProjectService = Depends(get_service)) -> FileResponse:
    path, filename = service.artifact_file(artifact_id)
    media = "text/markdown" if filename.endswith(".md") else "application/json"
    return FileResponse(path, media_type=media, filename=filename)
