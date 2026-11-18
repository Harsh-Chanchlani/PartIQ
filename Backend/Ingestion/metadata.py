"""
Automatic document metadata via the LLM.

Instead of hard-coding `component="ESP32", manufacturer="Espressif"` per file
(or writing regexes per vendor), the LLM reads the first pages and returns
structured metadata. Values the user supplies at upload time always win.
"""

import logging

from Backend.generation.prompts import metadata_messages

log = logging.getLogger(__name__)

FIELDS = ("title", "document_type", "manufacturer", "component", "part_numbers", "component_category", "revision", "publication_date")


def extract_metadata(llm, filename: str, pages: list[dict], max_chars: int = 6000) -> dict:
    text = "\n\n".join(f"[page {p['page']}]\n{p['text']}" for p in pages[:3])[:max_chars]
    try:
        result = llm.chat_json(metadata_messages(filename, text), max_tokens=400) or {}
    except Exception as exc:  # LLM down shouldn't block ingestion
        log.warning("Metadata extraction failed for %s: %s", filename, exc)
        return {}
    metadata = {key: result.get(key) for key in FIELDS}
    if not isinstance(metadata["part_numbers"], list):
        metadata["part_numbers"] = [metadata["part_numbers"]] if metadata["part_numbers"] else []
    return metadata
