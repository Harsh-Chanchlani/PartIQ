"""
Datasheet uploads: validate → store the PDF → index it in Qdrant in the background.

Indexing reuses the existing ingestion code (Docs/DATASHEET_UPLOAD.md):
PartIQ's `extract_pdf` (called page by page for progress), `chunk_pages`,
`embed_text` (via app/ingest.prepare_chunks), the shared BGE-M3 embedder and
Qdrant client (app/citations), and `VectorStore` (via app/ingest.store_chunks).

Status lives in SQLite (`uploaded_datasheets`), so a restart never leaves a
record "in progress": the service marks leftovers FAILED / INTERRUPTED when it
starts. Parts created here (`uploaded_components`) are Tier B, unreviewed and
never selectable for circuits (see catalogue.selectable).
"""

import hashlib
import logging
import re
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pymupdf
from pydantic import BaseModel, Field
from qdrant_client import models
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from Backend.app import citations
from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.config import get_settings
from Backend.app.ingest import prepare_chunks, store_chunks
from Backend.app.project.db import UploadedComponent, UploadedDatasheet, now
from Backend.app.project.service import NotFound, ServiceError
from Backend.app.schemas import Component
from Backend.Ingestion.pdf_extractor import extract_pdf

log = logging.getLogger(__name__)

ACTIVE = ("QUEUED", "EXTRACTING", "EMBEDDING")
IN_PROGRESS = ("EXTRACTING", "EMBEDDING")
MIN_CHARS_PER_PAGE = 200
EMBED_BATCH = 16
UPLOAD_INDEX_FIELDS = ("component_id", "doc_hash", "source")
NO_TEXT_MESSAGE = "This looks like a scanned PDF. Upload a text-based datasheet (no OCR in this version)."
VECTOR_DB_MESSAGE = "The vector database (Qdrant) is not reachable. Start it and press Retry."
EXTRACT_SHARE, EMBED_START, EMBED_END = 45, 50, 90  # progress bands (%)


class UploadProblem(ServiceError):
    """A rejected request, with its HTTP status, error code and optional extra fields."""

    def __init__(self, status_code: int, error_code: str, message: str, **extra):
        super().__init__(message)
        self.status_code, self.error_code, self.extra = status_code, error_code, extra


class _Failed(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


class NewPart(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    manufacturer: str = Field(min_length=1, max_length=80)
    part_number: str = Field(min_length=1, max_length=80)
    category: str = Field(pattern=r"^[a-z0-9_]+$", max_length=64)


def slugify(text: str, max_length: int = 48) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")[:max_length].strip("_")


def sanitize_filename(name: str | None) -> str:
    """Base name only, safe characters, .pdf suffix (the stored file is named by hash anyway)."""
    base = re.split(r"[\\/]", name or "")[-1]
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")[:120] or "datasheet"
    return base if base.lower().endswith(".pdf") else f"{base}.pdf"


def display_name(component_id: str, manufacturer: str | None, part_number: str | None) -> str:
    return f"{component_id}__{slugify(manufacturer or '') or 'unknown'}__{slugify(part_number or '') or 'unknown'}__datasheet.pdf"


def doc_hash_filter(doc_hash: str) -> models.Filter:
    """Points of one uploaded document (never curated ones, which carry `file_hash` instead)."""
    return models.Filter(must=[
        models.FieldCondition(key="doc_hash", match=models.MatchValue(value=doc_hash)),
        models.FieldCondition(key="source", match=models.MatchValue(value="upload")),
    ])


class DatasheetService:
    def __init__(self, sessions: sessionmaker[Session], runtime_dir: Path, catalogue: Catalogue | None = None,
                 qdrant_factory: Callable | None = None, embedder_factory: Callable | None = None,
                 collection: str | None = None, max_bytes: int | None = None, run_inline: bool = False):
        """`run_inline` processes uploads in the calling thread (tests); otherwise one worker thread."""
        settings = get_settings()
        self.sessions = sessions
        self.files_dir = Path(runtime_dir).resolve() / "datasheets"
        self._catalogue = catalogue
        self.qdrant_factory = qdrant_factory or citations.get_qdrant_client
        self.embedder_factory = embedder_factory or citations.get_embedder
        self.collection = collection or settings.qdrant_collection
        self.max_bytes = max_bytes or settings.datasheet_max_mb * 1024 * 1024
        self.executor = None if run_inline else ThreadPoolExecutor(max_workers=1, thread_name_prefix="datasheet")
        self._lock = threading.Lock()  # guards status transitions against a concurrent delete
        self.recover_interrupted()

    @property
    def catalogue(self) -> Catalogue:
        return self._catalogue or default_catalogue()

    def path_of(self, doc_hash: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{64}", doc_hash):
            raise ValueError("bad document hash")
        return self.files_dir / f"{doc_hash}.pdf"

    # ── records ──────────────────────────────────────────────────────────────
    def file_for_label(self, label: str) -> Path | None:
        """The stored PDF of an indexed upload, found by the file label its citations carry (display_name)."""
        with self.sessions() as session:
            row = session.scalars(select(UploadedDatasheet).where(UploadedDatasheet.display_name == label)
                                  .where(UploadedDatasheet.status == "DONE")).first()
            path = self.path_of(row.doc_hash) if row else None
        return path if path is not None and path.is_file() else None

    def recover_interrupted(self) -> int:
        """Mark records a previous process left in progress as FAILED / INTERRUPTED."""
        with self.sessions.begin() as session:
            rows = session.scalars(select(UploadedDatasheet).where(UploadedDatasheet.status.in_(ACTIVE))).all()
            for row in rows:
                row.status, row.error_code = "FAILED", "INTERRUPTED"
                row.error_message = "Processing was interrupted (the server restarted). Press Retry to index it again."
            return len(rows)

    def get(self, datasheet_id: str) -> UploadedDatasheet:
        with self.sessions() as session:
            row = session.get(UploadedDatasheet, datasheet_id)
            if row is None:
                raise NotFound(f"no datasheet {datasheet_id}")
            return row

    def list_datasheets(self, component_id: str | None = None) -> list[UploadedDatasheet]:
        with self.sessions() as session:
            query = select(UploadedDatasheet).order_by(UploadedDatasheet.created_at.desc())
            if component_id:
                query = query.where(UploadedDatasheet.component_id == component_id)
            return list(session.scalars(query))

    def uploaded_components(self) -> list[Component]:
        """Uploaded parts as Tier B catalogue entries for search and the tree (never for selection)."""
        with self.sessions() as session:
            rows = session.scalars(select(UploadedComponent).order_by(UploadedComponent.created_at)).all()
        return [Component(id=r.component_id, name=r.name, category=r.category, manufacturer=r.manufacturer,
                          part_number=r.part_number, tier="B", origin="upload") for r in rows]

    def _update(self, datasheet_id: str, **fields) -> bool:
        with self.sessions.begin() as session:
            row = session.get(UploadedDatasheet, datasheet_id)
            if row is None:
                return False
            for key, value in fields.items():
                setattr(row, key, value)
            return True

    # ── upload ───────────────────────────────────────────────────────────────
    def check_pdf(self, data: bytes) -> int:
        """Page count of a valid, unencrypted PDF; raises UploadProblem otherwise."""
        if len(data) > self.max_bytes:
            raise UploadProblem(413, "FILE_TOO_LARGE", f"The file is larger than {self.max_bytes // (1024 * 1024)} MB.")
        if not data.startswith(b"%PDF"):
            raise UploadProblem(400, "NOT_A_PDF", "This file is not a PDF.")
        try:
            with pymupdf.open(stream=data, filetype="pdf") as doc:
                if doc.needs_pass or doc.is_encrypted:
                    raise UploadProblem(400, "ENCRYPTED_PDF", "This PDF is password-protected or encrypted. Upload an unlocked copy.")
                pages = len(doc)
        except UploadProblem:
            raise
        except Exception as exc:
            raise UploadProblem(400, "INVALID_PDF", "This PDF could not be opened (damaged or not a real PDF).") from exc
        if pages == 0:
            raise UploadProblem(400, "INVALID_PDF", "This PDF has no pages.")
        return pages

    def _free_id(self, session: Session, base: str) -> str:
        taken = {c.id for c in self.catalogue.all()} | set(session.scalars(select(UploadedComponent.component_id)))
        candidate, n = base, 2
        while candidate in taken:
            candidate, n = f"{base}_{n}", n + 1
        return candidate

    def upload(self, data: bytes, filename: str | None, component_id: str | None = None,
               new_part: NewPart | None = None) -> tuple[UploadedDatasheet, bool]:
        """Store a PDF and queue it. Returns (record, created); a duplicate file returns the existing record."""
        if (component_id is None) == (new_part is None):
            raise UploadProblem(422, "invalid_request", "Give either component_id or new_part, not both.")
        pages = self.check_pdf(data)
        doc_hash = hashlib.sha256(data).hexdigest()
        with self._lock, self.sessions.begin() as session:
            existing = session.scalar(select(UploadedDatasheet).where(UploadedDatasheet.doc_hash == doc_hash))
            if existing is not None:
                if component_id and existing.component_id != component_id:
                    raise UploadProblem(409, "DUPLICATE_OTHER_COMPONENT",
                                        f"This file is already uploaded for {existing.component_id}.",
                                        datasheet_id=existing.id)
                return existing, False

            if new_part is not None:
                if new_part.category not in {c.category for c in self.catalogue.all()}:
                    raise UploadProblem(422, "invalid_request", f"Unknown category {new_part.category!r}.")
                component_id = slugify(new_part.name)
                if not component_id:
                    raise UploadProblem(422, "invalid_request", "The part name needs letters or digits.")
                suggestion = self._free_id(session, component_id)
                if suggestion != component_id:
                    raise UploadProblem(409, "COMPONENT_ID_TAKEN",
                                        f"A part with id {component_id!r} already exists. Use that part, or rename "
                                        f"the new one (free id: {suggestion!r}).", suggestion=suggestion)
                session.add(UploadedComponent(component_id=component_id, name=new_part.name,
                                              manufacturer=new_part.manufacturer, part_number=new_part.part_number,
                                              category=new_part.category))
                manufacturer, part_number = new_part.manufacturer, new_part.part_number
            else:
                manufacturer, part_number = self._owner(session, component_id)

            path = self.path_of(doc_hash)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            record = UploadedDatasheet(component_id=component_id, original_filename=sanitize_filename(filename),
                                       display_name=display_name(component_id, manufacturer, part_number),
                                       doc_hash=doc_hash, size_bytes=len(data), page_count=pages, status="QUEUED")
            session.add(record)
        self._enqueue(record.id)
        return self.get(record.id), True

    def _owner(self, session: Session, component_id: str) -> tuple[str | None, str | None]:
        """(manufacturer, part_number) of an existing catalogue or uploaded part."""
        try:
            c = self.catalogue.get(component_id)
            return c.manufacturer, c.part_number
        except KeyError:
            pass
        uploaded = session.get(UploadedComponent, component_id)
        if uploaded is None:
            raise UploadProblem(404, "UNKNOWN_COMPONENT", f"No component {component_id!r} in the catalogue or uploads.")
        return uploaded.manufacturer, uploaded.part_number

    def _enqueue(self, datasheet_id: str) -> None:
        if self.executor is None:
            self.process(datasheet_id)
        else:
            self.executor.submit(self.process, datasheet_id)

    # ── processing ───────────────────────────────────────────────────────────
    def process(self, datasheet_id: str) -> None:
        """Index one QUEUED upload; every outcome is written to its record."""
        with self._lock:  # QUEUED → EXTRACTING atomically, so a concurrent delete can't race it
            with self.sessions.begin() as session:
                row = session.get(UploadedDatasheet, datasheet_id)
                if row is None or row.status != "QUEUED":
                    return
                row.status, row.progress, row.error_code, row.error_message = "EXTRACTING", 0, None, None
                doc_hash, component_id, name_on_file = row.doc_hash, row.component_id, row.display_name
        try:
            chunks_stored = self._index(datasheet_id, doc_hash, component_id, name_on_file)
            self._update(datasheet_id, status="DONE", progress=100, chunk_count=chunks_stored, completed_at=now())
            log.info("datasheet %s indexed: %d chunks", datasheet_id, chunks_stored)
        except _Failed as failure:
            log.warning("datasheet %s failed: %s", datasheet_id, failure.code)
            self._update(datasheet_id, status="FAILED", error_code=failure.code, error_message=failure.message)
        except Exception as exc:  # never leave a record stuck in progress
            log.exception("datasheet %s: unexpected error", datasheet_id)
            self._update(datasheet_id, status="FAILED", error_code="INTERNAL_ERROR",
                         error_message=f"Indexing failed ({type(exc).__name__}).")

    def _index(self, datasheet_id: str, doc_hash: str, component_id: str, file_label: str) -> int:
        pages, page_count = self._extract(datasheet_id, self.path_of(doc_hash))
        if page_count == 0 or sum(len(p["text"]) for p in pages) / page_count < MIN_CHARS_PER_PAGE:
            raise _Failed("NO_TEXT_LAYER", NO_TEXT_MESSAGE)

        name, manufacturer, part_number = self._describe(component_id)
        payload = {"manufacturer": manufacturer, "part_number": part_number, "source_file": file_label,
                   "doc_hash": doc_hash, "source": "upload", "review_status": "unreviewed"}
        chunks = prepare_chunks(pages, component_id, name, file_label, payload)
        if not chunks:
            raise _Failed("NO_TEXT_LAYER", NO_TEXT_MESSAGE)
        for index, chunk in enumerate(chunks):
            chunk["chunk_id"] = f"{doc_hash[:16]}:{index}"

        client = self._vector_db()
        self._reject_curated_copy(client, doc_hash)
        self._update(datasheet_id, status="EMBEDDING", progress=EMBED_START)
        vectors = self._embed(datasheet_id, [c["embed_text"] for c in chunks])
        try:
            stored = store_chunks(client, self.collection, f"upload-{doc_hash[:16]}", chunks, vectors, UPLOAD_INDEX_FIELDS)
        except Exception as exc:
            log.warning("qdrant write failed: %s", exc)
            raise _Failed("VECTOR_DB_UNAVAILABLE", VECTOR_DB_MESSAGE) from exc
        self._update(datasheet_id, page_count=page_count)
        return stored

    def _extract(self, datasheet_id: str, path: Path) -> tuple[list[dict], int]:
        """The existing extractor, one page at a time (one-page temp PDFs) so progress is per page."""
        pages: list[dict] = []
        with pymupdf.open(path) as doc, tempfile.TemporaryDirectory() as tmp:
            total = len(doc)
            for index in range(total):
                single = pymupdf.open()
                single.insert_pdf(doc, from_page=index, to_page=index)
                one_page = Path(tmp) / f"page_{index + 1}.pdf"
                single.save(one_page)
                single.close()
                pages += [{"page": index + 1, "text": p["text"]} for p in extract_pdf(one_page)]
                self._update(datasheet_id, progress=int(EXTRACT_SHARE * (index + 1) / total))
        return pages, total

    def _describe(self, component_id: str) -> tuple[str, str | None, str | None]:
        try:
            c = self.catalogue.get(component_id)
            return c.name, c.manufacturer, c.part_number
        except KeyError:
            with self.sessions() as session:
                u = session.get(UploadedComponent, component_id)
            return (u.name, u.manufacturer, u.part_number) if u else (component_id, None, None)

    def _vector_db(self):
        try:
            client = self.qdrant_factory()
            client.get_collections()  # cheap reachability check before the expensive embedding
            return client
        except Exception as exc:
            log.warning("qdrant unavailable: %s", exc)
            raise _Failed("VECTOR_DB_UNAVAILABLE", VECTOR_DB_MESSAGE) from exc

    def _reject_curated_copy(self, client, doc_hash: str) -> None:
        if not client.collection_exists(self.collection):
            return
        curated = models.Filter(must=[models.FieldCondition(key="file_hash", match=models.MatchValue(value=doc_hash))])
        if client.count(self.collection, count_filter=curated, exact=True).count > 0:
            raise _Failed("ALREADY_CURATED", "This PDF is already part of the curated datasheet set; it is indexed and cited already.")

    def _embed(self, datasheet_id: str, texts: list[str]) -> np.ndarray:
        try:
            embedder = self.embedder_factory()
        except Exception as exc:
            log.warning("embedder unavailable: %s", exc)
            raise _Failed("EMBEDDER_UNAVAILABLE", "The embedding model could not be loaded (is it downloaded? "
                          "EMBED_LOCAL_FILES_ONLY=true never downloads it).") from exc
        parts = []
        for start in range(0, len(texts), EMBED_BATCH):
            parts.append(np.asarray(embedder.embed(texts[start:start + EMBED_BATCH])))
            done = min(len(texts), start + EMBED_BATCH)
            self._update(datasheet_id, progress=EMBED_START + int((EMBED_END - EMBED_START) * done / len(texts)))
        return np.vstack(parts)

    # ── delete / retry ───────────────────────────────────────────────────────
    def delete(self, datasheet_id: str) -> None:
        """Remove the Qdrant points (doc_hash filter), the file and the record; refused while indexing."""
        with self._lock:
            row = self.get(datasheet_id)
            if row.status in IN_PROGRESS:
                raise UploadProblem(409, "IN_PROGRESS", "This datasheet is being indexed; delete it when it finishes.")
            try:
                client = self.qdrant_factory()
                if client.collection_exists(self.collection):
                    client.delete(self.collection, points_selector=models.FilterSelector(filter=doc_hash_filter(row.doc_hash)))
            except Exception as exc:
                if row.status == "DONE":  # its chunks are in Qdrant: don't orphan them
                    raise UploadProblem(503, "VECTOR_DB_UNAVAILABLE", VECTOR_DB_MESSAGE) from exc
                log.warning("qdrant delete skipped for failed upload %s: %s", datasheet_id, exc)
            self.path_of(row.doc_hash).unlink(missing_ok=True)
            with self.sessions.begin() as session:
                session.delete(session.get(UploadedDatasheet, datasheet_id))
                session.flush()
                others = session.scalar(select(UploadedDatasheet.id).where(UploadedDatasheet.component_id == row.component_id))
                uploaded = session.get(UploadedComponent, row.component_id)
                if uploaded is not None and others is None:
                    session.delete(uploaded)  # an uploaded part with no datasheet left is removed too

    def retry(self, datasheet_id: str) -> UploadedDatasheet:
        with self._lock:
            row = self.get(datasheet_id)
            if row.status != "FAILED":
                raise UploadProblem(409, "NOT_FAILED", "Only a failed upload can be retried.")
            if not self.path_of(row.doc_hash).is_file():
                raise UploadProblem(410, "FILE_MISSING", "The uploaded file is gone; delete this entry and upload again.")
            self._update(datasheet_id, status="QUEUED", progress=0, error_code=None, error_message=None)
        self._enqueue(datasheet_id)
        return self.get(datasheet_id)
