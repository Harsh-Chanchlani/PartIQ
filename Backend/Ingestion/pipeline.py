"""
End-to-end ingestion: PDF → pages → chunks → metadata → embeddings → Qdrant.

The document id is a hash of the file's bytes, so uploading the same PDF twice
replaces its chunks instead of duplicating them.
"""

import hashlib
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path

from Backend import services
from Backend.config import settings
from Backend.Ingestion.chunker import chunk_pages
from Backend.Ingestion.metadata import extract_metadata
from Backend.Ingestion.pdf_extractor import extract_pdf, pdf_title

log = logging.getLogger(__name__)


def file_document_id(path: Path) -> str:
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return f"doc-{digest[:16]}"


def embed_text(chunk: dict, doc_meta: dict) -> str:
    """Text actually embedded: a short context header + the chunk.

    The header ("ESP32-S3 datasheet › Electrical Characteristics") lets a bare
    table row be found by questions that name the part or the section.
    """
    context = " › ".join(
        str(x)
        for x in (doc_meta.get("component") or doc_meta.get("title") or doc_meta.get("filename"), chunk.get("section"))
        if x
    )
    return f"{context}\n{chunk['text']}" if context else chunk["text"]


def ingest_pdf(pdf_path: str | Path, original_filename: str | None = None, overrides: dict | None = None, force: bool = False) -> dict:
    pdf_path = Path(pdf_path)
    filename = original_filename or pdf_path.name
    overrides = {k: v for k, v in (overrides or {}).items() if v}

    embedder = services.get("embedder")
    store = services.get("store")
    registry = services.get("registry")

    document_id = file_document_id(pdf_path)

    # ── Early exit: skip re-embedding if already ingested ────────────────────
    # The document_id is a SHA-256 hash of the file bytes, so the same file
    # always produces the same id. If it's already in the registry AND Qdrant
    # has its chunks, there is nothing to do — return the cached record.
    if not force:
        existing = registry.get(document_id)
        if existing and store.count(document_id) > 0:
            log.info("Already ingested %s (%s) — skipping. Use force=True to re-ingest.", filename, document_id)
            return existing

    # keep a copy of the original so the UI can open the cited page
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    stored_pdf = settings.uploads_dir / f"{document_id}.pdf"
    if pdf_path.resolve() != stored_pdf.resolve():
        shutil.copyfile(pdf_path, stored_pdf)

    pages = extract_pdf(stored_pdf, use_ocr=settings.use_ocr)
    if not pages:
        raise ValueError(f"No extractable text in {filename}. If it is a scanned PDF, set PDF_USE_OCR=true.")

    metadata = {"filename": filename, "title": pdf_title(stored_pdf)}
    if settings.llm_metadata_extraction:
        metadata.update({k: v for k, v in extract_metadata(services.get("llm"), filename, pages).items() if v})
    metadata.update(overrides)

    chunks = chunk_pages(pages, settings.chunk_max_chars, settings.chunk_overlap_chars)
    doc_fields = {
        "filename": filename,
        "component": metadata.get("component"),
        "manufacturer": metadata.get("manufacturer"),
        "document_type": metadata.get("document_type"),
        "revision": metadata.get("revision"),
    }
    for chunk in chunks:
        chunk.update(doc_fields)
        chunk["embed_text"] = embed_text(chunk, metadata)

    vectors = embedder.embed([c["embed_text"] for c in chunks])

    store.ensure_collection(vectors.shape[1])
    store.delete_document(document_id)  # idempotent re-ingest
    stored = store.upsert_chunks(document_id, chunks, vectors)

    record = {
        "document_id": document_id,
        **metadata,
        "pages": len(pages),
        "chunks": stored,
        "tables": sum(c["is_table"] for c in chunks),
        "ingested_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    registry.put(record)
    log.info("Ingested %s → %s (%d pages, %d chunks)", filename, document_id, len(pages), stored)
    return record


def delete_document(document_id: str) -> bool:
    services.get("store").delete_document(document_id)
    record = services.get("registry").remove(document_id)
    (settings.uploads_dir / f"{document_id}.pdf").unlink(missing_ok=True)
    return record is not None
