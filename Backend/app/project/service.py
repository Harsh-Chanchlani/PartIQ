"""
Project service: create, change, restore and read projects (synchronous).

* A successful generation inserts one immutable version plus its artifacts and
  only then becomes the project's current version.
* A failed generation still inserts a version (so the attempt is on record),
  with a FAILED artifact for the step that failed; the previous version stays
  current and its files are untouched.
* LLM unavailable (decomposition / change interpretation) → LLMUnavailable,
  and nothing is stored.
* Artifact files: <runtime>/projects/<project_uuid>/<version_uuid>/<type>.<ext>,
  built only from UUIDs and the fixed artifact types; paths are checked to stay
  inside the runtime folder.
"""

import json
import logging
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session, sessionmaker

from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.design.decompose import decompose
from Backend.app.design.models import Decomposition
from Backend.app.llm import LLMClient, LLMError
from Backend.app.project.artifacts import (
    EXTENSIONS,
    GENERATOR_VERSIONS,
    PreviousArtifact,
    Regeneration,
    RegenerationError,
    StoredRequirements,
    regenerate,
)
from Backend.app.project.db import Artifact, Message, Project, ProjectVersion, new_id, now
from Backend.app.project.mock_routing import pick_fixture
from Backend.app.project.modify import (
    ChangeImpact,
    ChangeRequest,
    NeedsClarification,
    apply_change,
    change_context,
    changed_requirements,
    component_changes,
    interpret,
    new_checks,
)
from Backend.app.requirements import wants_defaults
from Backend.app.schemas import CheckResult, GenerateResponse, SelectedPart

log = logging.getLogger(__name__)
UNTITLED = "Untitled project"


class ServiceError(Exception):
    status_code, error_code = 500, "internal_error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotFound(ServiceError):
    status_code, error_code = 404, "not_found"


class Conflict(ServiceError):
    status_code, error_code = 409, "conflict"


class LLMUnavailable(ServiceError):
    status_code, error_code = 503, "llm_unavailable"


@dataclass
class Outcome:
    """Result of creating a project or posting a message."""

    status: str  # UPDATED | NEEDS_CLARIFICATION | FAILED
    project: Project
    version: ProjectVersion | None = None
    question: str | None = None
    impact: ChangeImpact | None = None
    error: dict | None = None
    result: GenerateResponse | None = None
    extra: dict = field(default_factory=dict)


def _uuid(value: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise NotFound(f"no such id: {value!r}") from None


class ProjectService:
    def __init__(self, sessions: sessionmaker[Session], runtime_dir: Path, catalogue: Catalogue | None = None,
                 cite: bool = True, decompose_fixture: str | None = None, modify_fixture: str | None = None):
        """Fixtures (mock mode) default to keyword routing on the message (project/mock_routing.py)."""
        self.sessions = sessions
        self.runtime_dir = Path(runtime_dir).resolve()
        self._catalogue = catalogue
        self.cite = cite
        self.decompose_fixture, self.modify_fixture = decompose_fixture, modify_fixture

    @property
    def catalogue(self) -> Catalogue:
        return self._catalogue or default_catalogue()

    # ── files ────────────────────────────────────────────────────────────────
    def _relative_path(self, project_id: str, version_id: str, artifact_type: str) -> Path:
        if artifact_type not in EXTENSIONS:
            raise ValueError(f"unknown artifact type {artifact_type!r}")
        return Path("projects") / _uuid(project_id) / _uuid(version_id) / f"{artifact_type}.{EXTENSIONS[artifact_type]}"

    def _absolute(self, relative: str | Path) -> Path:
        path = (self.runtime_dir / relative).resolve()
        if not path.is_relative_to(self.runtime_dir / "projects"):
            raise NotFound("artifact file is outside the runtime folder")
        return path

    def _write(self, relative: Path, content: Any, artifact_type: str) -> None:
        path = self._absolute(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        text = content if EXTENSIONS[artifact_type] == "md" else json.dumps(content, indent=2, ensure_ascii=False)
        path.write_text(text, encoding="utf-8")

    def _read(self, artifact: Artifact) -> Any:
        text = self._absolute(artifact.storage_path).read_text(encoding="utf-8")
        return text if EXTENSIONS[artifact.artifact_type] == "md" else json.loads(text)

    # ── lookups ──────────────────────────────────────────────────────────────
    def _project(self, session: Session, project_id: str) -> Project:
        project = session.get(Project, _uuid(project_id))
        if project is None or project.deleted_at is not None:
            raise NotFound(f"no project {project_id}")
        return project

    def _version(self, session: Session, project: Project, version_id: str) -> ProjectVersion:
        version = session.get(ProjectVersion, _uuid(version_id))
        if version is None or version.project_id != project.id:
            raise NotFound(f"no version {version_id} in project {project.id}")
        return version

    @staticmethod
    def artifacts_of(session: Session, version_id: str) -> list[Artifact]:
        rows = session.scalars(select(Artifact).where(Artifact.project_version_id == version_id)).all()
        order = {t: i for i, t in enumerate(GENERATOR_VERSIONS)}
        return sorted(rows, key=lambda a: order.get(a.artifact_type, 99))

    @staticmethod
    def is_failed(artifacts: list[Artifact]) -> bool:
        return any(a.status == "FAILED" for a in artifacts)

    def _previous(self, session: Session, version: ProjectVersion | None) -> dict[str, PreviousArtifact]:
        if version is None:
            return {}
        previous = {}
        for a in self.artifacts_of(session, version.id):
            if a.status != "CURRENT":
                continue
            content = self._read(a) if a.artifact_type == "explanation" else None
            previous[a.artifact_type] = PreviousArtifact(a.input_hash, a.content_hash, a.storage_path, content)
        return previous

    def _content(self, session: Session, version: ProjectVersion, artifact_type: str) -> Any:
        artifact = next((a for a in self.artifacts_of(session, version.id) if a.artifact_type == artifact_type), None)
        return self._read(artifact) if artifact and artifact.storage_path else None

    # ── generation + storage ─────────────────────────────────────────────────
    def _store(self, session: Session, project: Project, stored: StoredRequirements, summary: str,
               parent: ProjectVersion | None, llm: LLMClient | None) -> tuple[ProjectVersion, Regeneration | None, dict | None]:
        """Generate with hash reuse and insert a new version (current on success, FAILED otherwise)."""
        number = (session.scalar(select(func.max(ProjectVersion.version_number))
                                 .where(ProjectVersion.project_id == project.id)) or 0) + 1
        version_id = new_id()
        try:
            regen = regenerate(stored, self._previous(session, parent), llm, self.catalogue, cite=self.cite)
        except RegenerationError as exc:
            log.warning("regeneration failed for project %s: %s", project.id, exc.message)
            return self._store_failure(session, project, stored, summary, parent, number, version_id,
                                       exc.artifact_type, exc.error_code, exc.message), None, \
                {"error_code": exc.error_code, "message": exc.message, "artifact_type": exc.artifact_type}
        except Exception as exc:  # unexpected: record it, keep the previous version current
            log.exception("unexpected regeneration error")
            message = f"generation failed ({type(exc).__name__})"
            return self._store_failure(session, project, stored, summary, parent, number, version_id,
                                       "design", "internal_error", message), None, \
                {"error_code": "internal_error", "message": message, "artifact_type": "design"}

        written: list[Path] = []
        try:
            version = ProjectVersion(id=version_id, project_id=project.id, version_number=number,
                                     parent_version_id=parent.id if parent else None, change_summary=summary,
                                     requirements=stored.model_dump(mode="json"),
                                     design=regen.result.design.model_dump(mode="json") if regen.result.design else None,
                                     notes=list(regen.result.notes))
            session.add(version)
            session.flush()
            for built in regen.artifacts:
                if built.reused:
                    path = built.previous.storage_path
                else:
                    relative = self._relative_path(project.id, version_id, built.artifact_type)
                    self._write(relative, built.content, built.artifact_type)
                    written.append(self._absolute(relative))
                    path = relative.as_posix()
                session.add(Artifact(project_version_id=version_id, artifact_type=built.artifact_type,
                                     input_hash=built.input_hash, content_hash=built.content_hash, storage_path=path,
                                     status="CURRENT", generator_version=GENERATOR_VERSIONS[built.artifact_type],
                                     reused=built.reused))
            project.current_version_id = version_id
            project.mode = regen.result.mode
            project.updated_at = now()
            session.flush()
        except Exception:
            for path in written:  # best effort: no orphan files for a version that was never stored
                path.unlink(missing_ok=True)
            raise
        return version, regen, None

    def _store_failure(self, session: Session, project: Project, stored: StoredRequirements, summary: str,
                       parent: ProjectVersion | None, number: int, version_id: str, artifact_type: str,
                       error_code: str, message: str) -> ProjectVersion:
        version = ProjectVersion(id=version_id, project_id=project.id, version_number=number,
                                 parent_version_id=parent.id if parent else None,
                                 change_summary=f"FAILED: {summary}", requirements=stored.model_dump(mode="json"),
                                 design=None, notes=[])
        session.add(version)
        session.flush()
        session.add(Artifact(project_version_id=version_id, artifact_type=artifact_type, status="FAILED",
                             generator_version=GENERATOR_VERSIONS[artifact_type], error=f"{error_code}: {message}"))
        project.updated_at = now()
        session.flush()
        return version

    def _current(self, session: Session, project: Project) -> ProjectVersion | None:
        return session.get(ProjectVersion, project.current_version_id) if project.current_version_id else None

    def _parts(self, session: Session, version: ProjectVersion | None) -> list[SelectedPart]:
        data = self._content(session, version, "parts") if version else None
        return [SelectedPart.model_validate(p) for p in data or []]

    def _checks(self, session: Session, version: ProjectVersion | None) -> list[CheckResult]:
        data = self._content(session, version, "checks") if version else None
        return [CheckResult.model_validate(c) for c in data or []]

    @staticmethod
    def _say(session: Session, project: Project, role: str, content: str, data: Any = None) -> None:
        session.add(Message(project_id=project.id, role=role, content=content, structured_data=data))

    # ── create ───────────────────────────────────────────────────────────────
    def _decompose(self, message: str, history: list[dict], llm: LLMClient | None) -> Decomposition:
        try:
            fixture = self.decompose_fixture or pick_fixture("decompose", " ".join([*(t["content"] for t in history), message]))
            return decompose(message, history, llm, self.catalogue, fixture=fixture)
        except LLMError as exc:
            log.warning("decomposition failed: %s", exc)
            raise LLMUnavailable("The AI service is unavailable right now. Nothing was changed; please try again.") from exc

    def _first_version(self, session: Session, project: Project, dec: Decomposition, description: str,
                       wants_default_power: bool, llm: LLMClient | None) -> Outcome:
        if wants_default_power and dec.power is None:
            dec = dec.model_copy(update={"power": "usb"})
        stored = StoredRequirements(decomposition=dec, description=description)
        version, regen, error = self._store(session, project, stored, "Initial design", None, llm)
        if error:
            self._say(session, project, "assistant", f"Generation failed: {error['message']}", {"status": "FAILED", "error": error})
            return Outcome("FAILED", project, version, error=error)
        self._say(session, project, "assistant", f"Created version {version.version_number} ({regen.result.mode} mode).",
                  {"status": "UPDATED", "version_id": version.id, "rebuilt": regen.rebuilt})
        return Outcome("UPDATED", project, version, result=regen.result)

    def create(self, message: str, llm: LLMClient | None = None) -> Outcome:
        """Decompose the request (503 if the LLM is down: nothing is stored), then store v1."""
        dec = self._decompose(message, [], llm)
        with self.sessions.begin() as session:
            project = Project(name=dec.project_name or UNTITLED, description=message)
            session.add(project)
            session.flush()
            self._say(session, project, "user", message)
            if dec.questions:
                self._say(session, project, "assistant", " ".join(dec.questions),
                          {"status": "NEEDS_CLARIFICATION", "questions": dec.questions})
                return Outcome("NEEDS_CLARIFICATION", project, question=" ".join(dec.questions),
                               extra={"questions": dec.questions})
            return self._first_version(session, project, dec, message, wants_defaults(message), llm)

    # ── change by chat ───────────────────────────────────────────────────────
    def post_message(self, project_id: str, message: str, llm: LLMClient | None = None) -> Outcome:
        """Modification flow (or, before v1 exists, the continued creation chat)."""
        with self.sessions() as session:
            project = self._project(session, project_id)
            current = self._current(session, project)
            history = [{"role": m.role, "content": m.content} for m in self.messages(project_id)]
            if current is None:
                dec = self._decompose(message, history, llm)
            else:
                stored = StoredRequirements.model_validate(current.requirements)
                parts = self._parts(session, current)
                try:
                    fixture = self.modify_fixture or pick_fixture("modify", message)
                    change = interpret(message, stored, parts, llm, self.catalogue, fixture=fixture)
                except LLMError as exc:
                    log.warning("change interpretation failed: %s", exc)
                    raise LLMUnavailable("The AI service is unavailable right now. Nothing was changed; "
                                         "please try again.") from exc

        with self.sessions.begin() as session:
            project = self._project(session, project_id)
            self._say(session, project, "user", message)
            if current is None:
                if dec.questions:
                    self._say(session, project, "assistant", " ".join(dec.questions),
                              {"status": "NEEDS_CLARIFICATION", "questions": dec.questions})
                    return Outcome("NEEDS_CLARIFICATION", project, question=" ".join(dec.questions))
                user_text = " ".join([project.description, message])
                return self._first_version(session, project, dec, user_text, wants_defaults(user_text), llm)
            current = session.get(ProjectVersion, current.id)
            try:
                new_stored = apply_change(stored, change, change_context(stored, self.catalogue))
            except NeedsClarification as exc:
                self._say(session, project, "assistant", str(exc),
                          {"status": "NEEDS_CLARIFICATION", "requested": change.model_dump()})
                return Outcome("NEEDS_CLARIFICATION", project, question=str(exc))

            summary = _summary(change)
            version, regen, error = self._store(session, project, new_stored, summary, current, llm)
            if error:
                self._say(session, project, "assistant", f"That change failed: {error['message']} "
                          f"Version {current.version_number} is still current.",
                          {"status": "FAILED", "error": error, "requested": change.model_dump()})
                return Outcome("FAILED", project, version, error=error)
            if change.kind == "rename":
                project.name = new_stored.decomposition.project_name
            impact = ChangeImpact(
                requested=change, changed_requirements=changed_requirements(stored, new_stored),
                changed_components=component_changes(parts, regen.result.parts),
                rebuilt_artifacts=regen.rebuilt, reused_artifacts=regen.reused,
                new_warnings=new_checks(self._checks(session, current), regen.result.checks, "WARN"),
                new_failures=new_checks(self._checks(session, current), regen.result.checks, "FAIL"),
            )
            self._say(session, project, "assistant", f"{summary}: saved as version {version.version_number}.",
                      {"status": "UPDATED", "version_id": version.id, "impact": impact.model_dump(mode="json")})
            return Outcome("UPDATED", project, version, impact=impact, result=regen.result)

    # ── read / rename / delete ───────────────────────────────────────────────
    def list_projects(self) -> list[Project]:
        with self.sessions() as session:
            return list(session.scalars(select(Project).where(Project.deleted_at.is_(None))
                                        .order_by(Project.updated_at.desc())))

    def get(self, project_id: str) -> tuple[Project, ProjectVersion | None, list[Artifact]]:
        with self.sessions() as session:
            project = self._project(session, project_id)
            current = self._current(session, project)
            return project, current, self.artifacts_of(session, current.id) if current else []

    def version_numbers(self, version_ids: list[str]) -> dict[str, int]:
        """version id → version number (for project lists)."""
        ids = [v for v in version_ids if v]
        if not ids:
            return {}
        with self.sessions() as session:
            rows = session.execute(select(ProjectVersion.id, ProjectVersion.version_number)
                                   .where(ProjectVersion.id.in_(ids))).all()
            return {vid: number for vid, number in rows}

    def rename(self, project_id: str, name: str) -> Project:
        with self.sessions.begin() as session:
            project = self._project(session, project_id)
            project.name, project.updated_at = name, now()
            return project

    def delete(self, project_id: str) -> None:
        """Soft delete: hidden from every route; rows and files are kept."""
        with self.sessions.begin() as session:
            project = self._project(session, project_id)
            project.deleted_at = now()

    def messages(self, project_id: str) -> list[Message]:
        with self.sessions() as session:
            project = self._project(session, project_id)
            # rowid (SQLite insertion order) breaks created_at ties within one transaction
            return list(session.scalars(select(Message).where(Message.project_id == project.id)
                                        .order_by(Message.created_at, literal_column("rowid"))))

    def versions(self, project_id: str) -> list[tuple[ProjectVersion, list[Artifact]]]:
        with self.sessions() as session:
            project = self._project(session, project_id)
            rows = session.scalars(select(ProjectVersion).where(ProjectVersion.project_id == project.id)
                                   .order_by(ProjectVersion.version_number)).all()
            return [(v, self.artifacts_of(session, v.id)) for v in rows]

    def version(self, project_id: str, version_id: str) -> tuple[Project, ProjectVersion, list[Artifact]]:
        with self.sessions() as session:
            project = self._project(session, project_id)
            version = self._version(session, project, version_id)
            return project, version, self.artifacts_of(session, version.id)

    def restore(self, project_id: str, version_id: str) -> ProjectVersion:
        """A NEW version copied from `version_id` (later versions are kept)."""
        with self.sessions.begin() as session:
            project = self._project(session, project_id)
            source = self._version(session, project, version_id)
            artifacts = self.artifacts_of(session, source.id)
            if self.is_failed(artifacts) or source.design is None:
                raise Conflict(f"version {source.version_number} failed to generate and cannot be restored")
            number = session.scalar(select(func.max(ProjectVersion.version_number))
                                    .where(ProjectVersion.project_id == project.id)) + 1
            version = ProjectVersion(id=new_id(), project_id=project.id, version_number=number,
                                     parent_version_id=project.current_version_id,
                                     change_summary=f"Restored version {source.version_number}",
                                     requirements=source.requirements, design=source.design, notes=source.notes)
            session.add(version)
            session.flush()
            for a in artifacts:
                session.add(Artifact(project_version_id=version.id, artifact_type=a.artifact_type,
                                     input_hash=a.input_hash, content_hash=a.content_hash, storage_path=a.storage_path,
                                     status="CURRENT", generator_version=a.generator_version, reused=True))
            project.current_version_id = version.id
            project.mode = source.design.get("mode")
            project.updated_at = now()
            self._say(session, project, "assistant", f"Restored version {source.version_number} as version {number}.",
                      {"status": "UPDATED", "version_id": version.id, "restored_from": source.id})
            return version

    def artifact_file(self, artifact_id: str) -> tuple[Path, str]:
        """(absolute path, download file name) of a stored artifact of a live project."""
        with self.sessions() as session:
            artifact = session.get(Artifact, _uuid(artifact_id))
            if artifact is None or artifact.storage_path is None:
                raise NotFound(f"no artifact {artifact_id}")
            version = session.get(ProjectVersion, artifact.project_version_id)
            self._project(session, version.project_id)  # 404 for deleted projects
            path = self._absolute(artifact.storage_path)
            if not path.is_file():
                raise NotFound(f"artifact file for {artifact_id} is missing")
            return path, f"{artifact.artifact_type}.{EXTENSIONS[artifact.artifact_type]}"

    def result_of(self, version: ProjectVersion, artifacts: list[Artifact]) -> GenerateResponse | None:
        """Rebuild the full API result of a stored version from its artifact files."""
        if version.design is None or self.is_failed(artifacts):
            return None
        content = {a.artifact_type: self._read(a) for a in artifacts if a.storage_path}
        design = version.design
        return GenerateResponse(
            project_type=design.get("template_id"), mode=design.get("mode", "template"), design=design,
            parts=content["parts"], bom=content["bom"]["lines"], bom_total_inr=content["bom"]["total_inr"],
            bom_partial=content["bom"]["partial"], pin_map=content["pin_map"], wiring=content["circuit"],
            checks=content["checks"], firmware=content["firmware"]["files"], firmware_note=content["firmware"]["note"],
            wokwi_diagram=content["wokwi"]["diagram"], simulation_notes=content["wokwi"]["simulation_notes"],
            explanation=content["explanation"], notes=version.notes or [],
            unsupported=design.get("unsupported_requirements", []),
        )

    def purge_files(self, project_id: str) -> None:
        """Delete a project's artifact folder (tests and maintenance only; the API never calls it)."""
        shutil.rmtree(self._absolute(Path("projects") / _uuid(project_id)), ignore_errors=True)


def _summary(change: ChangeRequest) -> str:
    target = f" {change.target}" if change.target and change.kind in ("set_parameter", "add_block") else ""
    value = "" if change.value is None else f" → {('on' if change.value else 'off') if isinstance(change.value, bool) else change.value}"
    return f"{change.kind.replace('_', ' ')}{target}{value}"
