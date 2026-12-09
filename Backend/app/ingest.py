"""
Datasheet ingestion for ProtoPilot, built on PartIQ's ingestion modules.

pdf_extractor → chunker → Embedder → VectorStore, with `component_id` and
`file_hash` added to every point's payload. A PDF whose SHA-256 is already in
the collection is skipped, so re-running is safe. The LLM metadata step of the
PartIQ pipeline is not used: the component is known from datasheet_map.json.

`prepare_chunks` and `store_chunks` are shared with user uploads
(app/uploads/service.py), so there is one ingestion path.
"""

import hashlib
import logging
import warnings
from pathlib import Path

from qdrant_client import QdrantClient, models

from Backend.app.catalogue import Catalogue
from Backend.Ingestion.chunker import chunk_pages
from Backend.Ingestion.pdf_extractor import extract_pdf
from Backend.Ingestion.pipeline import embed_text
from Backend.retrieval.vector_store import VectorStore

log = logging.getLogger(__name__)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def file_to_component(mapping: dict[str, list[str]]) -> dict[str, str]:
    """Invert {component_id: [files]} to {filename: component_id} (the last owner of a shared file)."""
    return {name: cid for cid, files in mapping.items() for name in files}


def file_owners(mapping: dict[str, list[str]]) -> dict[str, list[str]]:
    """Invert {component_id: [files]} to {filename: [component_ids]} in map order (a PDF may be shared)."""
    owners: dict[str, list[str]] = {}
    for cid, files in mapping.items():
        for name in files:
            owners.setdefault(name, []).append(cid)
    return owners


def is_ingested(client: QdrantClient, collection: str, file_hash: str, component_id: str | None = None) -> bool:
    if not client.collection_exists(collection):
        return False
    must = [models.FieldCondition(key="file_hash", match=models.MatchValue(value=file_hash))]
    if component_id:
        must.append(models.FieldCondition(key="component_id", match=models.MatchValue(value=component_id)))
    return client.count(collection, count_filter=models.Filter(must=must), exact=True).count > 0


def _ensure_indexes(client: QdrantClient, collection: str, fields: tuple[str, ...] = ("component_id", "file_hash")) -> None:
    for field in fields:
        with warnings.catch_warnings():  # no-op (and warns) in embedded mode
            warnings.simplefilter("ignore")
            try:
                client.create_payload_index(collection, field, models.PayloadSchemaType.KEYWORD)
            except Exception as exc:  # already exists, or unsupported
                log.debug("payload index %s: %s", field, exc)


def prepare_chunks(pages: list[dict], component_id: str, component_name: str | None, filename: str,
                   extra: dict | None = None) -> list[dict]:
    """PartIQ chunking + the context header to embed, tagged with the component (and `extra` payload)."""
    chunks = chunk_pages(pages)
    meta = {"component": component_name or component_id, "filename": filename}
    for chunk in chunks:
        chunk.update(filename=filename, component=meta["component"], document_type="datasheet",
                     component_id=component_id, **(extra or {}))
        chunk["embed_text"] = embed_text(chunk, meta)
    return chunks


def store_chunks(client: QdrantClient, collection: str, document_id: str, chunks: list[dict], vectors,
                 index_fields: tuple[str, ...] = ("component_id", "file_hash")) -> int:
    """Replace `document_id`'s points with these chunks (PartIQ's VectorStore); return how many were stored."""
    store = VectorStore(collection, client=client)
    store.ensure_collection(vectors.shape[1])
    _ensure_indexes(client, collection, index_fields)
    store.delete_document(document_id)
    return store.upsert_chunks(document_id, chunks, vectors)


def ingest_pdf_for_component(pdf: Path, component_id: str, component_name: str | None,
                             client: QdrantClient, embedder, collection: str, shared: bool = False) -> int:
    """Ingest one PDF for one component; return the number of chunks stored.

    `shared`: the PDF also serves other components, so its points get a per-component
    document id (otherwise each owner's ingest would replace the previous owner's points)."""
    file_hash = file_sha256(pdf)
    pages = extract_pdf(pdf)
    chunks = prepare_chunks(pages, component_id, component_name, pdf.name, {"file_hash": file_hash})
    if not chunks:  # PartIQ's pipeline would crash on an empty embed batch
        raise ValueError(f"{pdf.name}: no extractable text (scanned PDF?)")
    vectors = embedder.embed([c["embed_text"] for c in chunks])
    document_id = f"doc-{file_hash[:16]}"  # same id PartIQ's pipeline would give this file
    if shared:
        document_id += f"-{component_id}"
    return store_chunks(client, collection, document_id, chunks, vectors)


MIN_CHARS_PER_PAGE = 200  # below this a PDF is scanned or has a broken text layer: nothing to cite


def chars_per_page(pdf: Path) -> float:
    """Average extractable characters per page (0 if the PDF cannot be opened)."""
    import pymupdf

    try:
        with pymupdf.open(pdf) as doc:
            return sum(len(page.get_text()) for page in doc) / max(doc.page_count, 1)
    except Exception:  # unreadable PDF: let the ingest step report the real error
        return float(MIN_CHARS_PER_PAGE)


def ingest_datasheets(datasheet_dir: Path, mapping: dict[str, list[str]], catalogue: Catalogue,
                      client: QdrantClient, embedder, collection: str) -> list[dict]:
    """Ingest every PDF in `datasheet_dir`; return one status row per (file, owning component)."""
    owners = file_owners(mapping)
    report = []
    for pdf in sorted(Path(datasheet_dir).glob("*.pdf")):
        ids = owners.get(pdf.name)
        if not ids:
            report.append({"file": pdf.name, "component_id": None, "status": "skipped: not in datasheet_map.json",
                           "chunks": 0})
            continue
        density = chars_per_page(pdf)
        if density < MIN_CHARS_PER_PAGE:
            report += [{"file": pdf.name, "component_id": cid, "chunks": 0,
                        "status": f"skipped: almost no text ({density:.0f} chars/page; scanned?)"} for cid in ids]
            continue
        for component_id in ids:
            row = {"file": pdf.name, "component_id": component_id, "status": "", "chunks": 0}
            report.append(row)
            try:
                if is_ingested(client, collection, file_sha256(pdf), component_id):
                    row["status"] = "skipped: already ingested"
                    continue
                try:
                    name = catalogue.get(component_id).name
                except KeyError:  # mapped ahead of its workbook rows
                    name = None
                row["chunks"] = ingest_pdf_for_component(pdf, component_id, name, client, embedder, collection,
                                                         shared=len(ids) > 1)
                row["status"] = "ingested"
            except Exception as exc:  # one bad PDF must not stop the batch
                log.exception("failed to ingest %s for %s", pdf.name, component_id)
                row["status"] = f"error: {type(exc).__name__}: {exc}"
    return report
