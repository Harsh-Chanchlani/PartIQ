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

from Backend.app import cancel
from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.config import get_settings
from Backend.app.design.agent import (
    AgentState,
    Budget,
    build,
    decomposition_of,
    review_items,
    revise_plan,
    run_agent,
    state_summary,
)
from Backend.app.design.catalogue_pack import agent_catalogue
from Backend.app.design.tools import ToolBox
from Backend.app.design.decompose import decompose
from Backend.app.design.models import Decomposition
from Backend.app.llm import LLMClient, LLMError, served_by, served_scope
from Backend.app.architecture import build_views
from Backend.app.project.artifacts import (
    ARCHITECTURE,
    EXTENSIONS,
    GENERATOR_VERSIONS,
    PreviousArtifact,
    Regeneration,
    RegenerationError,
    StoredRequirements,
    architecture_inputs,
    content_hash,
    data_fingerprint,
    input_hash,
    regenerate,
)
from Backend.app.project.db import Artifact, Message, Project, ProjectVersion, new_id, now
from Backend.app.project.intent import answer_question, classify, decide_improvement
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
from Backend.app.project.respond import LabelledPart, NextAction, TurnResult, default_actions, write_reply
from Backend.app.requirements import wants_defaults
from Backend.app.schemas import CheckResult, DesignPlan, GenerateResponse, SelectedPart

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

    status: str  # UPDATED | NEEDS_CLARIFICATION | FAILED | ANSWERED (no new version)
    project: Project
    version: ProjectVersion | None = None
    question: str | None = None
    impact: ChangeImpact | None = None
    error: dict | None = None
    result: GenerateResponse | None = None
    extra: dict = field(default_factory=dict)
    reply: str | None = None  # the assistant's chat reply (design agent)
    next_actions: list[dict] = field(default_factory=list)  # follow-up buttons
    intent: str | None = None
    trace: list[dict] = field(default_factory=list)  # lookups the model made this turn ("How I decided")
    served_by: dict | None = None  # which LLM answered: {provider: primary|nvidia|grok|groq|mock, ...}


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
        catalogue = agent_catalogue(self.catalogue) if stored.agent is not None else self.catalogue
        try:
            regen = regenerate(stored, self._previous(session, parent), llm, catalogue, cite=self.cite)
            cancel.check()  # stopped while generating: nothing is written (the transaction rolls back)
        except cancel.Cancelled:
            raise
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
        served = served_by() if role == "assistant" else None
        if served:  # every assistant message records which LLM (HPC primary or the backup) produced it
            data = {**(data or {}), "served_by": served}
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
        """Create a project from the first message (see `_create`); records which LLM answered."""
        with served_scope():
            outcome = self._create(message, llm)
            outcome.served_by = served_by()
            return outcome

    def _create(self, message: str, llm: LLMClient | None = None) -> Outcome:
        """Plan and build v1 with the design agent (or, with DESIGN_AGENT=false, the decomposition flow).
        503 if the LLM is down: nothing is stored."""
        if get_settings().design_agent:
            tools = self._tools()
            plan, state = self._run_agent(message, [], llm, no_questions=False, tools=tools)
            cancel.check()
            with self.sessions.begin() as session:
                project = Project(name=plan.project_name or UNTITLED, description=message)
                session.add(project)
                session.flush()
                self._say(session, project, "user", message)
                if state is None:
                    return self._ask(session, project, plan.blocking_questions, plan, tools)
                return self._agent_version(session, project, state, message, "Initial design", None, llm,
                                           intent="create", lead=self._lead(plan), tools=tools)
        dec = self._decompose(message, [], llm)
        cancel.check()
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
        """One chat message in a project (see `_post_message`); records which LLM answered."""
        with served_scope():
            outcome = self._post_message(project_id, message, llm)
            outcome.served_by = served_by()
            return outcome

    def _post_message(self, project_id: str, message: str, llm: LLMClient | None = None) -> Outcome:
        """Modification flow (or, before v1 exists, the continued creation chat)."""
        with self.sessions() as session:
            project = self._project(session, project_id)
            current = self._current(session, project)
            stored = StoredRequirements.model_validate(current.requirements) if current else None
        if (stored.agent is not None) if stored else get_settings().design_agent:
            return self._agent_message(project_id, message, current, stored, llm)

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

        cancel.check()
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

    # ── design agent ─────────────────────────────────────────────────────────
    @staticmethod
    def _llm_down(exc: Exception) -> LLMUnavailable:
        log.warning("design agent LLM call failed: %s", exc)
        return LLMUnavailable("The AI service is unavailable right now. Nothing was changed; please try again.")

    def _tools(self) -> ToolBox:
        """Lookup tools for one user message (catalogue incl. uploads; datasheets only when citations are on)."""
        return ToolBox(agent_catalogue(self.catalogue), datasheets=self.cite)

    def _run_agent(self, message: str, history: list[dict], llm: LLMClient | None,
                   no_questions: bool, tools: ToolBox | None = None) -> tuple[DesignPlan, AgentState | None]:
        try:
            return run_agent(message, history, llm, agent_catalogue(self.catalogue), no_questions=no_questions,
                             tools=tools)
        except LLMError as exc:
            raise self._llm_down(exc) from exc

    @staticmethod
    def _with_trace(turn: TurnResult, tools: ToolBox | None) -> TurnResult:
        if tools is None or not tools.trace:
            return turn
        lookups = [line[2:] for line in tools.evidence().splitlines()]
        evidence = "" if tools.strict else "\n".join(tools.evidence_text)  # relaxed: looked-up numbers may be quoted
        return turn.model_copy(update={"lookups": lookups, "trace": tools.trace_json(), "evidence_text": evidence})

    @staticmethod
    def _lead(plan: DesignPlan) -> str:
        return f"Planned {plan.project_name}: {plan.plain_language_restatement or plan.goal_summary}".strip().rstrip(":")

    def _reply(self, session: Session, project: Project, turn: TurnResult, llm: LLMClient | None,
               data: dict) -> tuple[str, list[dict]]:
        text = write_reply(turn, llm)
        turn.served_by = served_by()
        actions = [a.model_dump() for a in turn.next_steps]
        self._say(session, project, "assistant", text, {**data, "intent": turn.intent, "next_actions": actions,
                                                         "trace": turn.trace})
        return text, actions

    def _ask(self, session: Session, project: Project, questions: list[str], plan: DesignPlan | None = None,
             tools: ToolBox | None = None) -> Outcome:
        turn = self._with_trace(TurnResult(intent="clarify", question=" ".join(questions)), tools)
        text, _ = self._reply(session, project, turn, None, {
            "status": "NEEDS_CLARIFICATION", "questions": questions,
            "plan": plan.model_dump(mode="json") if plan else None})
        return Outcome("NEEDS_CLARIFICATION", project, question=text, extra={"questions": questions}, reply=text,
                       intent="clarify", trace=turn.trace)

    def _answer(self, session: Session, project: Project, turn: TurnResult, llm: LLMClient | None,
                tools: ToolBox | None = None) -> Outcome:
        turn = self._with_trace(turn, tools)
        text, actions = self._reply(session, project, turn, llm, {"status": "ANSWERED"})
        return Outcome("ANSWERED", project, reply=text, next_actions=actions, intent=turn.intent, trace=turn.trace)

    def _labelled(self, result: GenerateResponse) -> list[LabelledPart]:
        catalogue = agent_catalogue(self.catalogue)
        out = []
        for p in result.parts:
            try:
                name = catalogue.get(p.component_id).name
            except KeyError:
                name = p.component_id
            out.append(LabelledPart(ref=p.ref or p.role, name=name, label=p.provenance or "VERIFIED"))
        out += [LabelledPart(ref=i.ref, name=f"{i.generic_name} (not in catalogue)", label=i.provenance)
                for i in result.off_catalogue]
        return out

    @staticmethod
    def _built(result: GenerateResponse) -> str:
        if result.mode == "template":
            return f"Used the verified {str(result.project_type).replace('_', ' ')} template ({len(result.parts)} parts)."
        off = len(result.off_catalogue)
        wires = [c for c in result.wiring if not c.unresolved]
        return (f"Chose {len(result.parts)} catalogue part(s)" + (f" and {off} part(s) not in the catalogue" if off else "")
                + f", wired {len(wires)} connection(s)"
                + (f" ({len(result.wiring) - len(wires)} still unresolved)" if len(wires) < len(result.wiring) else "")
                + " and ran the rule checks.")

    def _agent_version(self, session: Session, project: Project, state: AgentState, description: str, summary: str,
                       parent: ProjectVersion | None, llm: LLMClient | None, intent: str, lead: str,
                       assumption: str | None = None, old_state: AgentState | None = None,
                       old_result: GenerateResponse | None = None, tools: ToolBox | None = None) -> Outcome:
        """Store an agent state as a new version and write the reply."""
        stored = StoredRequirements(decomposition=decomposition_of(state), agent=state, description=description)
        version, regen, error = self._store(session, project, stored, summary, parent, llm)
        if error:
            text = f"That didn't work: {error['message']}." + (
                f" Version {parent.version_number} is still current." if parent else "")
            self._say(session, project, "assistant", text, {"status": "FAILED", "error": error, "intent": intent})
            return Outcome("FAILED", project, version, error=error, reply=text, intent=intent)
        result = regen.result
        review = review_items(result.parts, result.wiring, result.checks, result.off_catalogue, state.review_notes)
        status = result.design.status.value if result.design else None
        impact = None
        if parent is not None and old_state is not None:
            impact = ChangeImpact(
                summary=summary, changed_requirements=_plan_changes(old_state, state),
                changed_components=component_changes(old_result.parts if old_result else [], result.parts),
                rebuilt_artifacts=regen.rebuilt, reused_artifacts=regen.reused,
                new_warnings=new_checks(old_result.checks if old_result else [], result.checks, "WARN"),
                new_failures=new_checks(old_result.checks if old_result else [], result.checks, "FAIL"))
        turn = TurnResult(intent=intent, done=[d for d in (lead, self._built(result)) if d], version=version.version_number,
                          status=status, parts=self._labelled(result), needs_check=review, assumption=assumption,
                          next_steps=default_actions(status, review))
        turn = self._with_trace(turn, tools)
        data = {"status": "UPDATED", "version_id": version.id, "rebuilt": regen.rebuilt, "design_status": status}
        if impact is not None:
            data["impact"] = impact.model_dump(mode="json")
        text, actions = self._reply(session, project, turn, llm, data)
        return Outcome("UPDATED", project, version, impact=impact, result=result, reply=text, next_actions=actions,
                       intent=intent, trace=turn.trace)

    def _agent_message(self, project_id: str, message: str, current: ProjectVersion | None,
                       stored: StoredRequirements | None, llm: LLMClient | None) -> Outcome:
        """One chat message in a design-agent project: classify, then change / answer / review / redirect."""
        history = [{"role": m.role, "content": m.content} for m in self.messages(project_id)]
        last = next((m for m in reversed(self.messages(project_id)) if m.role == "assistant"), None)
        clarified = bool(last and isinstance(last.structured_data, dict)
                         and last.structured_data.get("status") == "NEEDS_CLARIFICATION")
        tools = self._tools()  # one lookup budget (20 calls, shared cache) for this whole message

        if current is None or stored is None or stored.agent is None:  # still before v1: continue the creation chat
            plan, state = self._run_agent(message, history, llm, no_questions=clarified, tools=tools)
            cancel.check()
            with self.sessions.begin() as session:
                project = self._project(session, project_id)
                self._say(session, project, "user", message)
                if state is None:
                    return self._ask(session, project, plan.blocking_questions, plan, tools)
                if project.name == UNTITLED:
                    project.name = plan.project_name or UNTITLED
                assumption = plan.assumptions[-1] if clarified and plan.assumptions else None
                return self._agent_version(session, project, state, " ".join([project.description, message]),
                                           "Initial design", None, llm, intent="create", lead=self._lead(plan),
                                           assumption=assumption, tools=tools)

        state = stored.agent
        with self.sessions() as session:
            version = session.get(ProjectVersion, current.id)
            result = self.result_of(version, self.artifacts_of(session, version.id))
        summary = state_summary(state, result)
        try:
            intent = classify(message, summary, history[-6:], llm, forbid_question=clarified,
                              fixture=pick_fixture("intent", message))
        except LLMError as exc:
            raise self._llm_down(exc) from exc
        review = review_items(result.parts, result.wiring, result.checks, result.off_catalogue,
                              state.review_notes) if result else list(state.review_notes)
        status = result.design.status.value if result and result.design else None
        budget = Budget()  # the agent's time budget covers everything this message does from here on

        def reply_only(turn: TurnResult) -> Outcome:
            cancel.check()
            with self.sessions.begin() as session:
                project = self._project(session, project_id)
                self._say(session, project, "user", message)
                return self._answer(session, project, turn, llm, tools)

        if intent.clarification_question and not clarified:
            cancel.check()
            with self.sessions.begin() as session:
                project = self._project(session, project_id)
                self._say(session, project, "user", message)
                return self._ask(session, project, [intent.clarification_question])

        if intent.kind == "new_project":
            return reply_only(TurnResult(intent="new_project", done=[
                f"That sounds like a different device ({intent.restated or message}). This project stays as it is; "
                "start a new project for it with the button below."],
                next_steps=[NextAction(label="Start a new project", message=message, kind="new_project")]))

        if intent.kind == "question":
            try:
                answer = answer_question(message, summary, llm, tools, budget)
            except LLMError as exc:
                raise self._llm_down(exc) from exc
            if tools.conflicts:  # a question makes no version: say it here instead of in a review list
                answer += "\n\n**Needs review**\n" + "\n".join(f"- {c}" for c in tools.conflicts)
            return reply_only(TurnResult(intent="question", answer=answer or "I could not find an answer to that.",
                                         next_steps=default_actions(status, review)[:2]))

        instruction, rewire, assumption = intent.restated or message, False, intent.assumption
        if intent.kind in ("report_problem", "improve"):
            concerns = review + [f"{c.status} {c.rule_id}: {c.message}" for c in (result.checks if result else [])
                                 if c.status in ("WARN", "UNKNOWN")]
            try:
                decision = decide_improvement(message, summary, concerns, llm, tools=tools, budget=budget)
            except LLMError as exc:
                raise self._llm_down(exc) from exc
            if not decision.apply and decision.options:
                return reply_only(TurnResult(
                    intent=intent.kind, done=[decision.rationale or "I found a few ways to improve this design."],
                    needs_check=concerns,
                    next_steps=[NextAction(label=o.label, message=o.instruction) for o in decision.options[:3]]))
            unresolved = bool(result and any(c.unresolved for c in result.wiring))
            instruction = decision.instruction or "Fix the open review items."
            rewire = decision.rewire or (intent.kind == "report_problem" and unresolved and "wir" in message.lower())
            assumption = decision.rationale or assumption

        try:
            plan = revise_plan(state, instruction, llm, budget, tools=tools)
            new_state = build(plan, llm, agent_catalogue(self.catalogue), previous=state, budget=budget,
                              rewire=rewire, tools=tools)
        except LLMError as exc:
            raise self._llm_down(exc) from exc
        cancel.check()
        with self.sessions.begin() as session:
            project = self._project(session, project_id)
            self._say(session, project, "user", message)
            parent = session.get(ProjectVersion, current.id)
            if plan.project_name and plan.project_name != state.plan.project_name and project.name == state.plan.project_name:
                project.name = plan.project_name
            return self._agent_version(session, project, new_state, stored.description, instruction[:300], parent, llm,
                                       intent=intent.kind, lead=f"Applied: {instruction}", assumption=assumption,
                                       old_state=state, old_result=result, tools=tools)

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

    def architecture(self, project_id: str, version_id: str) -> dict[str, Any]:
        """The Architecture-tab views of a version: {block_diagram, power_tree, pin_view}.

        Versions stored before these views existed get them built once (deterministic, no LLM) and stored as
        artifacts of that version, with the same input hashes a regeneration would give them.
        """
        with self.sessions.begin() as session:
            project = self._project(session, project_id)
            version = self._version(session, project, version_id)
            artifacts = self.artifacts_of(session, version.id)
            if self.is_failed(artifacts) or version.design is None:
                raise Conflict(f"version {version.version_number} failed to generate: it has no architecture views")
            have = {a.artifact_type: a for a in artifacts if a.artifact_type in ARCHITECTURE and a.storage_path}
            views = {t: self._read(a) for t, a in have.items()}
            missing = [t for t in ARCHITECTURE if t not in have]
            if missing:
                content = {a.artifact_type: self._read(a) for a in artifacts
                           if a.storage_path and a.artifact_type in ("parts", "circuit", "checks", "design")}
                stored = StoredRequirements.model_validate(version.requirements)
                catalogue = agent_catalogue(self.catalogue) if stored.agent is not None else self.catalogue
                design = content.get("design") or {}
                built = build_views(content.get("parts") or [], content.get("circuit") or [], content.get("checks") or [],
                                    catalogue, stored.wifi, design.get("off_catalogue", []))
                inputs = architecture_inputs({**content, "design": design}, stored.wifi, data_fingerprint(catalogue))
                for artifact_type in missing:
                    relative = self._relative_path(project.id, version.id, artifact_type)
                    self._write(relative, built[artifact_type], artifact_type)
                    session.add(Artifact(project_version_id=version.id, artifact_type=artifact_type,
                                         input_hash=input_hash(artifact_type, inputs[artifact_type]),
                                         content_hash=content_hash(built[artifact_type]),
                                         storage_path=relative.as_posix(), status="CURRENT",
                                         generator_version=GENERATOR_VERSIONS[artifact_type], reused=False))
                    views[artifact_type] = built[artifact_type]
            return {t: views[t] for t in ARCHITECTURE}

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
            plan=(content.get("design") or {}).get("plan"),
            off_catalogue=(content.get("design") or {}).get("off_catalogue", []),
        )

    def purge_files(self, project_id: str) -> None:
        """Delete a project's artifact folder (tests and maintenance only; the API never calls it)."""
        shutil.rmtree(self._absolute(Path("projects") / _uuid(project_id)), ignore_errors=True)


def _summary(change: ChangeRequest) -> str:
    target = f" {change.target}" if change.target and change.kind in ("set_parameter", "add_block") else ""
    value = "" if change.value is None else f" → {('on' if change.value else 'off') if isinstance(change.value, bool) else change.value}"
    return f"{change.kind.replace('_', ' ')}{target}{value}"


def _plan_changes(old: AgentState, new: AgentState) -> list[str]:
    """What changed between two agent states (plan fields, controller, template, parts)."""
    a, b = old.plan.model_dump(mode="json"), new.plan.model_dump(mode="json")
    changed = [f"plan.{k}" for k in a if a[k] != b.get(k)]
    if old.controller_id != new.controller_id:
        changed.append("controller")
    if old.template_id != new.template_id:
        changed.append("template")
    if [(p.key, p.component_id) for p in old.parts] != [(p.key, p.component_id) for p in new.parts]:
        changed.append("parts")
    return changed
