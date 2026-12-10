"""
SQLite storage (SQLAlchemy 2.x). Tables are created with `metadata.create_all`;
there is no Alembic and no auth: every project belongs to DEFAULT_USER_ID.

`project_versions` rows are immutable: an UPDATE raises before it reaches the
database. A change, a restore or a failed regeneration always inserts a new row.
"""

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.types import TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

DEFAULT_USER_ID = "default"


def new_id() -> str:
    return str(uuid.uuid4())


def now() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """Timestamps stored as UTC and always read back timezone-aware (SQLite drops the zone)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value.astimezone(UTC) if value is not None and value.tzinfo else value

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_id: Mapped[str] = mapped_column(String(64), default=DEFAULT_USER_ID, index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str | None] = mapped_column(String(16), nullable=True)  # template | dynamic (current version)
    current_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    structured_data: Mapped[Any] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class ProjectVersion(Base):
    __tablename__ = "project_versions"
    __table_args__ = (UniqueConstraint("project_id", "version_number"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    parent_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    change_summary: Mapped[str] = mapped_column(Text, default="")
    requirements: Mapped[Any] = mapped_column(JSON)
    design: Mapped[Any] = mapped_column(JSON, nullable=True)  # HardwareDesign; None when generation failed
    notes: Mapped[Any] = mapped_column(JSON, default=list)  # result notes (budget, status, catalogue gaps)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_version_id: Mapped[str] = mapped_column(ForeignKey("project_versions.id"), index=True)
    artifact_type: Mapped[str] = mapped_column(String(32))
    input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)  # relative to the runtime dir
    status: Mapped[str] = mapped_column(String(16))  # CURRENT | FAILED
    generator_version: Mapped[str] = mapped_column(String(32))
    reused: Mapped[bool] = mapped_column(Boolean, default=False)  # record copied from the previous version
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class UploadedComponent(Base):
    """A part created from an uploaded datasheet: Tier B, unreviewed, never selectable for circuits."""

    __tablename__ = "uploaded_components"

    component_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    manufacturer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    part_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    category: Mapped[str] = mapped_column(String(64))
    tier: Mapped[str] = mapped_column(String(1), default="B")  # fixed: uploads are never Tier A
    review_status: Mapped[str] = mapped_column(String(16), default="unreviewed")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class UploadedDatasheet(Base):
    """One uploaded PDF and its indexing status (QUEUED → EXTRACTING → EMBEDDING → DONE | FAILED)."""

    __tablename__ = "uploaded_datasheets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    component_id: Mapped[str] = mapped_column(String(64), index=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(255))  # <component>__<manufacturer>__<part>__datasheet.pdf
    doc_hash: Mapped[str] = mapped_column(String(64), unique=True)  # sha256 of the file
    size_bytes: Mapped[int] = mapped_column(Integer)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="QUEUED")
    progress: Mapped[int] = mapped_column(Integer, default=0)  # 0–100
    error_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class DatasheetEntry(Base):
    """The datasheet registry: every document that is (or should be) in the vector DB, curated or uploaded.

    Curated rows come from data/datasheet_map.json (id "cur-<doc_hash[:16]>", synced at startup and by
    scripts/sync_datasheet_registry.py); uploaded rows mirror uploaded_datasheets (same id). Status uses the upload
    vocabulary: QUEUED / EXTRACTING / EMBEDDING / DONE (indexed) / FAILED, plus NOT_INDEXED and MISSING (curated).
    """

    __tablename__ = "datasheets"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    file_name: Mapped[str] = mapped_column(String(255), index=True)
    component_ids: Mapped[list] = mapped_column(JSON, default=list)
    manufacturer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    part_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    doc_hash: Mapped[str] = mapped_column(String(64), unique=True)
    source: Mapped[str] = mapped_column(String(16))  # "curated" | "uploaded"
    status: Mapped[str] = mapped_column(String(16))
    review_status: Mapped[str] = mapped_column(String(16))  # "reviewed" (curated) | "unreviewed" (uploads)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class ImmutableVersionError(RuntimeError):
    """A project_versions row was modified after insert."""


@event.listens_for(ProjectVersion, "before_update")
def _versions_are_immutable(mapper, connection, target) -> None:
    raise ImmutableVersionError(f"project version {target.id} is immutable; create a new version instead")


def make_engine(url: str) -> Engine:
    """Engine for `url`; creates the SQLite file's folder and all tables."""
    kwargs: dict = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}  # FastAPI runs sync routes in a thread pool
        path = url.split("sqlite:///", 1)[-1]
        if path and path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, **kwargs)
    Base.metadata.create_all(engine)
    return engine


def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)
