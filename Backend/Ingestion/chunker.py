"""
Markdown-aware chunking.

Rules (structural only — no content-specific heuristics):
  * Chunks never cross a page boundary, so every chunk has exactly one page
    number to cite.
  * A Markdown heading updates the current *section*; the section title is
    stored as metadata and prepended to the text that gets embedded, so a
    table row like "|VDD|3.0|3.3|3.6|V|" still knows it lives under
    "Recommended Operating Conditions".
  * Tables are never cut mid-row. A table larger than `max_chars` is split by
    rows and every piece repeats the header row, so no piece loses its column names.
  * Consecutive chunks of ordinary text overlap by up to `overlap_chars`.
"""

import re

_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*)$")


def _clean_heading(line: str) -> str:
    title = _HEADING.match(line).group(1)
    return re.sub(r"[*_`]+", "", title).strip()


def _is_table_line(line: str) -> bool:
    return line.lstrip().startswith("|")


def _blocks(page_text: str):
    """Yield ("heading" | "table" | "text", content) blocks from page markdown."""
    lines = page_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if _HEADING.match(line):
            yield "heading", _clean_heading(line)
            i += 1
        elif _is_table_line(line):
            start = i
            while i < len(lines) and _is_table_line(lines[i]):
                i += 1
            yield "table", "\n".join(lines[start:i])
        else:
            start = i
            while i < len(lines) and lines[i].strip() and not _HEADING.match(lines[i]) and not _is_table_line(lines[i]):
                i += 1
            yield "text", "\n".join(lines[start:i])


def _split_table(table: str, max_chars: int) -> list[str]:
    rows = table.splitlines()
    if len(table) <= max_chars or len(rows) <= 3:
        return [table]
    header = rows[:2] if len(rows) > 1 and set(rows[1].replace("|", "").strip()) <= set("-: ") else rows[:1]
    body = rows[len(header):]
    pieces, current = [], []
    for row in body:
        if current and len("\n".join(header + current + [row])) > max_chars:
            pieces.append("\n".join(header + current))
            current = []
        current.append(row)
    if current:
        pieces.append("\n".join(header + current))
    return pieces


def _split_long_text(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    sentences = re.split(r"(?<=[.!?])\s+", text)
    pieces, current = [], ""
    for sentence in sentences:
        while len(sentence) > max_chars:  # pathological: no sentence breaks
            pieces.append(sentence[:max_chars])
            sentence = sentence[max_chars:]
        if current and len(current) + 1 + len(sentence) > max_chars:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)
    return pieces


def chunk_pages(pages: list[dict], max_chars: int = 1500, overlap_chars: int = 200) -> list[dict]:
    """
    pages: `[{"page": int, "text": str}]` from `extract_pdf`.
    returns: `[{"page", "section", "text", "is_table"}]`

    Blocks of one section on one page (captions, tables, footnotes, prose) are
    packed together up to `max_chars`, so "Table 7. Electrical characteristics"
    stays attached to its table and its footnotes.
    """
    chunks: list[dict] = []
    section = None  # carried across pages: a section often continues on the next page

    for page in pages:
        buffer: list[tuple[str, str]] = []  # (kind, text)

        def size() -> int:
            return len("\n\n".join(text for _, text in buffer))

        def flush(keep_overlap: bool = False):
            nonlocal buffer
            text = "\n\n".join(t for _, t in buffer).strip()
            if text and not all(kind == "overlap" for kind, _ in buffer):
                chunks.append({
                    "page": page["page"],
                    "section": section,
                    "text": text,
                    "is_table": any(kind == "table" for kind, _ in buffer),
                })
            tail = ""
            if keep_overlap and overlap_chars and buffer and buffer[-1][0] == "text":
                tail = buffer[-1][1][-overlap_chars:]
                tail = tail[tail.find(" ") + 1:] if " " in tail else ""
            buffer = [("overlap", tail)] if tail else []

        for kind, content in _blocks(page["text"]):
            if kind == "heading":
                flush()
                section = content
                continue

            pieces = _split_table(content, max_chars) if kind == "table" else _split_long_text(content, max_chars)
            for piece in pieces:
                if buffer and size() + len(piece) + 2 > max_chars:
                    flush(keep_overlap=(kind == "text"))
                buffer.append((kind, piece))

        flush()

    return chunks


def chunk_page(text: str, max_chars: int = 1500, overlap_chars: int = 200) -> list[str]:
    """Backwards-compatible helper used by the original smoke test."""
    return [c["text"] for c in chunk_pages([{"page": 1, "text": text}], max_chars, overlap_chars)]
