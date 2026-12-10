"""
The datasheet registry: one list of every document in (or meant for) the vector DB, curated or uploaded.

* Curated: every file in data/datasheet_map.json (one file may serve several components), id "cur-<sha256[:16]>",
  synced at API start (background) and by `python scripts/sync_datasheet_registry.py`.
* Uploaded: mirrored from `uploaded_datasheets` (same id, so upload progress polling keeps working) on every read.
* chunk_count comes from Qdrant (points with that file's hash: payload file_hash for curated, doc_hash for
  uploads). If Qdrant is down the previous count is kept.

Files are only ever resolved from a registry row (curated folder or the upload store), never from user input.
Page images are rendered with PyMuPDF and cached in <runtime_dir>/page_cache/.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from pathlib import Path

import pymupdf
from qdrant_client import models
from sqlalchemy import select

from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.config import get_settings
from Backend.app.project.db import DatasheetEntry, UploadedComponent, UploadedDatasheet

log = logging.getLogger(__name__)

PAGE_DPI_DEFAULT, PAGE_DPI_MIN, PAGE_DPI_MAX = 110, 50, 200
UPLOAD_STATUS_TERMINAL = {"DONE", "FAILED"}


class RegistryError(Exception):
    def __init__(self, status_code: int, error_code: str, message: str):
        super().__init__(message)
        self.status_code, self.error_code, self.message = status_code, error_code, message


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def title_from_file(file_name: str, manufacturer: str | None, part_number: str | None) -> str:
    """'lm2596_buck__ti__lm2596__datasheet.pdf' → 'TI LM2596 datasheet' (catalogue names win when known)."""
    parts = Path(file_name).stem.split("__")
    maker = manufacturer or (parts[1].replace("-", " ").upper() if len(parts) > 2 else None)
    number = part_number or (parts[2].replace("-", " ").upper() if len(parts) > 2 else Path(file_name).stem)
    maker = re.sub(r"\s*\(.*?\)", "", maker or "").strip()
    return f"{maker} {number} datasheet".strip()


class DatasheetRegistry:
    def __init__(self, sessions, upload_service, catalogue: Catalogue | None = None, qdrant_factory=None):
        self.sessions = sessions
        self.uploads = upload_service
        self._catalogue = catalogue
        self.qdrant_factory = qdrant_factory
        self._sync_lock = threading.Lock()

    @property
    def catalogue(self) -> Catalogue:
        return self._catalogue or default_catalogue()

    # ── sync ─────────────────────────────────────────────────────────────────
    def _qdrant(self):
        try:
            if self.qdrant_factory:
                return self.qdrant_factory()
            from Backend.app import citations

            client = citations.get_qdrant_client()
            client.get_collections()
            return client
        except Exception as exc:  # the registry works without Qdrant; only chunk counts go stale
            log.info("registry: Qdrant unavailable (%s); chunk counts not refreshed", type(exc).__name__)
            return None

    def _chunks(self, client, doc_hash: str, key: str) -> int | None:
        if client is None:
            return None
        collection = get_settings().qdrant_collection
        try:
            if not client.collection_exists(collection):
                return 0
            flt = models.Filter(must=[models.FieldCondition(key=key, match=models.MatchValue(value=doc_hash))])
            return client.count(collection, count_filter=flt, exact=True).count
        except Exception as exc:
            log.info("registry: chunk count failed (%s)", type(exc).__name__)
            return None

    def _maker(self, component_ids: list[str]) -> tuple[str | None, str | None]:
        for cid in component_ids:
            try:
                c = self.catalogue.get(cid)
                return c.manufacturer, c.part_number
            except KeyError:
                continue
        return None, None

    def sync_curated(self, mapping: dict[str, list[str]] | None = None, datasheet_dir: Path | None = None,
                     count_chunks: bool = True) -> dict:
        """Register every curated PDF of datasheet_map.json; drop curated rows no longer mapped."""
        from Backend.app.datasheets import load_datasheet_map
        from Backend.app.ingest import file_owners

        mapping = mapping if mapping is not None else load_datasheet_map()
        folder = datasheet_dir or get_settings().data_dir / "datasheets"
        client = self._qdrant() if count_chunks else None
        owners = file_owners(mapping)
        seen, summary = set(), {"registered": 0, "missing": 0}
        with self._sync_lock, self.sessions.begin() as session:
            for file_name, component_ids in owners.items():
                path = folder / file_name
                if not path.is_file():
                    summary["missing"] += 1
                    log.warning("registry: %s is mapped but not in %s", file_name, folder)
                    continue
                doc_hash = sha256(path)
                entry_id = f"cur-{doc_hash[:16]}"
                seen.add(entry_id)
                with pymupdf.open(path) as doc:
                    pages = doc.page_count
                chunks = self._chunks(client, doc_hash, "file_hash")
                manufacturer, part_number = self._maker(component_ids)
                row = session.get(DatasheetEntry, entry_id) or DatasheetEntry(id=entry_id, doc_hash=doc_hash)
                row.file_name, row.component_ids, row.page_count = file_name, list(component_ids), pages
                row.manufacturer, row.part_number = manufacturer, part_number
                row.title = title_from_file(file_name, manufacturer, part_number)
                row.source, row.review_status = "curated", "reviewed"
                if chunks is not None:
                    row.chunk_count = chunks
                    row.status = "DONE" if chunks > 0 else "NOT_INDEXED"
                elif not row.status:
                    row.status = "NOT_INDEXED"
                session.add(row)
                summary["registered"] += 1
            stale = session.scalars(select(DatasheetEntry).where(DatasheetEntry.source == "curated")).all()
            for row in stale:
                if row.id not in seen:
                    session.delete(row)
        summary["uploads"] = self.sync_uploads()
        return summary

    def sync_uploads(self) -> int:
        """Mirror uploaded_datasheets into the registry (cheap; runs before every read)."""
        with self.sessions.begin() as session:
            records = session.scalars(select(UploadedDatasheet)).all()
            ids = {r.id for r in records}
            for r in records:
                row = session.get(DatasheetEntry, r.id) or DatasheetEntry(id=r.id, doc_hash=r.doc_hash)
                manufacturer, part_number = self._maker([r.component_id])
                if manufacturer is None and part_number is None:
                    part = session.get(UploadedComponent, r.component_id)
                    if part:
                        manufacturer, part_number = part.manufacturer, part.part_number
                row.file_name, row.component_ids = r.display_name, [r.component_id]
                row.manufacturer, row.part_number = manufacturer, part_number
                row.title = title_from_file(r.display_name, manufacturer, part_number)
                row.page_count, row.chunk_count, row.doc_hash = r.page_count, r.chunk_count, r.doc_hash
                row.source, row.status, row.review_status = "uploaded", r.status, "unreviewed"
                row.created_at = r.created_at
                session.add(row)
            for row in session.scalars(select(DatasheetEntry).where(DatasheetEntry.source == "uploaded")).all():
                if row.id not in ids:
                    session.delete(row)
        return len(ids)

    def sync_in_background(self) -> None:
        def work():
            try:
                summary = self.sync_curated()
                log.info("datasheet registry synced: %s", summary)
            except Exception as exc:  # startup must never fail on the registry
                log.warning("datasheet registry sync failed: %s", type(exc).__name__)

        threading.Thread(target=work, name="registry-sync", daemon=True).start()

    # ── read ─────────────────────────────────────────────────────────────────
    def list(self, q: str | None = None, component_id: str | None = None, source: str | None = None,
             status: str | None = None, manufacturer: str | None = None, page: int = 1,
             page_size: int = 50) -> tuple[list[DatasheetEntry], int]:
        """Filtered, paginated entries. `q` matches title, file name, manufacturer, part number and component ids
        (case-insensitive); the registry holds tens to hundreds of rows, so filtering happens in Python."""
        self.sync_uploads()
        needle = (q or "").strip().lower()

        def keep(r: DatasheetEntry) -> bool:
            if source and r.source != source:
                return False
            if status and r.status != status:
                return False
            if component_id and component_id not in (r.component_ids or []):
                return False
            if manufacturer and manufacturer.lower() not in (r.manufacturer or "").lower():
                return False
            if needle:
                hay = " ".join([r.title or "", r.file_name, r.manufacturer or "", r.part_number or "",
                                *(r.component_ids or [])]).lower()
                return all(word in hay for word in needle.split())
            return True

        rows = sorted((r for r in self._all() if keep(r)), key=lambda r: (r.source != "uploaded", (r.title or r.file_name).lower()))
        start = (max(page, 1) - 1) * page_size
        return rows[start:start + page_size], len(rows)

    def _all(self) -> list[DatasheetEntry]:
        with self.sessions() as session:
            return session.scalars(select(DatasheetEntry)).all()

    def get(self, entry_id: str) -> DatasheetEntry:
        self.sync_uploads()
        with self.sessions() as session:
            row = session.get(DatasheetEntry, entry_id)
        if row is None:
            raise RegistryError(404, "not_found", "No such datasheet.")
        return row

    def by_hashes(self) -> dict[str, DatasheetEntry]:
        self.sync_uploads()
        return {r.doc_hash: r for r in self._all()}

    def path(self, entry: DatasheetEntry) -> Path:
        """The PDF of a registered entry (curated folder or upload store); 404 if the file is gone."""
        if entry.source == "curated":
            folder = (get_settings().data_dir / "datasheets").resolve()
            path = (folder / entry.file_name).resolve()
            if path.parent != folder:  # registry rows only hold plain names; refuse anything else
                raise RegistryError(404, "not_found", "No such datasheet file.")
        else:
            path = self.uploads.path_of(entry.doc_hash)
        if not path.is_file():
            raise RegistryError(404, "not_found", "The datasheet file is missing on disk.")
        return path

    def page_png(self, entry: DatasheetEntry, page: int, dpi: int = PAGE_DPI_DEFAULT) -> Path:
        """PNG of one page (1-based), rendered once and cached in <runtime_dir>/page_cache/."""
        dpi = min(max(int(dpi), PAGE_DPI_MIN), PAGE_DPI_MAX)
        if entry.page_count is not None and not 1 <= page <= entry.page_count:
            raise RegistryError(404, "not_found", f"Page {page} is outside 1–{entry.page_count}.")
        cache = get_settings().resolved_runtime_dir() / "page_cache"
        cache.mkdir(parents=True, exist_ok=True)
        out = cache / f"{entry.doc_hash}_{page}_{dpi}.png"
        if not out.is_file():
            with pymupdf.open(self.path(entry)) as doc:
                if not 1 <= page <= doc.page_count:
                    raise RegistryError(404, "not_found", f"Page {page} is outside 1–{doc.page_count}.")
                tmp = out.with_suffix(".tmp")
                doc[page - 1].get_pixmap(dpi=dpi).save(tmp, output="png")
                tmp.replace(out)
        return out


_registries: dict[int, DatasheetRegistry] = {}


def get_registry(service=None) -> DatasheetRegistry:
    """The registry for an upload service (default: the app's), one per service instance."""
    if service is None:
        from Backend.app.uploads.api import get_datasheet_service

        service = get_datasheet_service()
    key = id(service)
    if key not in _registries:
        _registries[key] = DatasheetRegistry(service.sessions, service, qdrant_factory=getattr(service, "qdrant_factory", None))
    return _registries[key]
