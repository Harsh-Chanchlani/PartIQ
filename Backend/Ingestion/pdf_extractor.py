"""
PDF → per-page Markdown.

Datasheets are mostly tables (electrical characteristics, absolute maximum
ratings, pin descriptions). Plain `page.get_text()` flattens those tables into
a stream of numbers with no column headers, which makes them useless to both
the retriever and the LLM. `pymupdf4llm` keeps tables as Markdown tables and
headings as `#` lines, so we use it and fall back to plain text only if it fails.
"""

import logging
import re
from pathlib import Path

import pymupdf

log = logging.getLogger(__name__)


def extract_pdf(pdf_path: str | Path, use_ocr: bool = False) -> list[dict]:
    """Return `[{"page": int (1-based), "text": str (markdown)}]`, skipping empty pages."""
    pdf_path = str(pdf_path)
    try:
        pages = _extract_markdown(pdf_path, use_ocr)
    except Exception as exc:  # layout engine can fail on unusual PDFs
        log.warning("Markdown extraction failed for %s (%s); falling back to plain text", pdf_path, exc)
        pages = _extract_plain(pdf_path)

    for p in pages:
        p["text"] = _clean(p["text"])

    empty = [p["page"] for p in pages if not p["text"].strip()]
    if empty:
        log.warning("%s: no text on pages %s (scanned? set PDF_USE_OCR=true)", pdf_path, empty)
    return [p for p in pages if p["text"].strip()]


_DOT_LEADER = re.compile(r"(?:\s?\.){6,}")


def _clean(text: str) -> str:
    """Collapse table-of-contents dot leaders (". . . . . 49") that waste tokens."""
    return _DOT_LEADER.sub(" … ", text).strip()


def _extract_markdown(pdf_path: str, use_ocr: bool) -> list[dict]:
    import pymupdf4llm

    chunks = pymupdf4llm.to_markdown(
        pdf_path,
        page_chunks=True,
        use_ocr=use_ocr,
        header=False,  # drop repeated page headers ("ESP32 Series Datasheet v4.9 …")
        footer=False,  # drop repeated footers / page numbers
        show_progress=False,
    )
    pages = []
    for index, chunk in enumerate(chunks, start=1):
        meta = chunk.get("metadata", {})
        page_number = meta.get("page_number") or meta.get("page") or index
        pages.append({"page": int(page_number), "text": chunk.get("text", "").strip()})
    return pages


def _extract_plain(pdf_path: str) -> list[dict]:
    with pymupdf.open(pdf_path) as document:
        return [
            {"page": number, "text": page.get_text("text", sort=True).strip()}
            for number, page in enumerate(document, start=1)
        ]


def pdf_title(pdf_path: str | Path) -> str | None:
    """Embedded PDF title metadata, if the publisher set one."""
    with pymupdf.open(str(pdf_path)) as document:
        title = (document.metadata or {}).get("title") or ""
    return title.strip() or None


if __name__ == "__main__":
    import sys

    for page in extract_pdf(sys.argv[1]):
        print(f"\n===== PAGE {page['page']} =====\n{page['text'][:800]}")
