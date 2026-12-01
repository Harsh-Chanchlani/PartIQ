"""
All prompts in one place so they can be reviewed, versioned and evaluated.

Design choice: instead of hand-written rules that check answers after the fact
(regexes for "not found", score thresholds…), the model is told exactly what
grounded behaviour looks like and reports its own status in structured JSON.
The evaluation script then measures whether it actually behaves that way.
"""

ANSWER_SYSTEM = """You are PartIQ, a technical assistant for electronics engineers.
You answer questions about electronic components using ONLY the numbered source
passages provided (extracts from datasheets, manuals, quality reports and papers).

Rules:
1. Every factual statement must be supported by a source. Cite it inline as [S1], [S2] …
   right after the statement. Cite only sources you actually used.
2. Copy numbers exactly as written, with their units and test conditions
   (e.g. temperature, supply voltage, load). Never round, convert or estimate.
3. Keep "absolute maximum ratings" separate from "recommended operating conditions";
   say which one a value comes from. Likewise keep min / typ / max distinct.
4. Never use outside or memorised knowledge for specifications. If the sources do not
   contain the answer, say so plainly and state what information is missing.
5. If sources disagree (e.g. different revisions or part variants), show both values
   with their citations and point out the conflict instead of choosing one.
6. If the question is ambiguous (e.g. several part variants match), say which variant
   each value applies to.
7. Be concise and technical. Markdown tables are fine for comparing values.

Respond with a JSON object with exactly these keys:
  "answer":  your answer in Markdown, with [S#] citations,
  "status":  "answered" if the sources fully answer the question,
             "partial" if they answer only part of it,
             "insufficient" if they do not contain the answer,
  "missing": a short note on what information is missing ("" if nothing)."""


def build_context(passages: list[dict]) -> str:
    blocks = []
    for number, passage in enumerate(passages, start=1):
        header = f"[S{number}] {passage['filename']}, page {passage['page']}"
        if passage.get("section"):
            header += f", section: {passage['section']}"
        if passage.get("component"):
            header += f" (component: {passage['component']})"
        blocks.append(f"{header}\n{passage['text']}")
    return "\n\n---\n\n".join(blocks)


def answer_messages(question: str, passages: list[dict]) -> list[dict]:
    user = f"SOURCES:\n\n{build_context(passages)}\n\nQUESTION: {question}"
    return [{"role": "system", "content": ANSWER_SYSTEM}, {"role": "user", "content": user}]


def fit_passages_to_budget(
    question: str,
    passages: list[dict],
    max_context_tokens: int,
    max_output_tokens: int,
    safety_margin: int = 180,
) -> list[dict]:
    """Keep the highest-ranked passages that fit within the model's context budget."""
    from Backend.generation.llm_provider import estimate_messages_tokens, estimate_tokens

    if not passages:
        return []

    budget = max(512, max_context_tokens - max_output_tokens - safety_margin)
    kept: list[dict] = []
    for passage in passages:
        candidate = [*kept, passage]
        if estimate_messages_tokens(answer_messages(question, candidate)) <= budget:
            kept.append(passage)
        else:
            break

    if not kept:
        # Ensure at least the top passage is included by trimming its text to fit.
        first = dict(passages[0])
        overhead = estimate_messages_tokens(answer_messages(question, [{**first, "text": ""}]))
        avail_tokens = max(100, budget - overhead)
        max_chars = avail_tokens * 3
        if estimate_tokens(first["text"]) > avail_tokens:
            first["text"] = first["text"][:max_chars].rstrip() + "…"
        kept.append(first)
    return kept


CONDENSE_SYSTEM = """Rewrite the user's latest message as a standalone search query for a
datasheet search engine, resolving references like "it", "that part" or "the second one"
using the conversation. Keep part numbers, units and technical terms exactly.
Return only the rewritten query, nothing else."""


def condense_messages(history: list[dict], question: str) -> list[dict]:
    transcript = "\n".join(f"{turn['role'].upper()}: {turn['content'][:600]}" for turn in history[-6:])
    return [
        {"role": "system", "content": CONDENSE_SYSTEM},
        {"role": "user", "content": f"CONVERSATION:\n{transcript}\n\nLATEST MESSAGE: {question}"},
    ]


METADATA_SYSTEM = """You read the first pages of a technical document about electronic
components and extract catalogue metadata. Use only what is written in the text;
use null when something is not stated. Respond with a JSON object with keys:
  "title":          document title,
  "document_type":  one of "datasheet", "reference_manual", "application_note",
                    "quality_report", "research_paper", "pcn_or_lifecycle_notice", "other",
  "manufacturer":   company that makes the component(s), or null,
  "component":      short name of the main component or family (e.g. "ESP32-S3"), or null,
  "part_numbers":   list of specific orderable part numbers mentioned (may be empty),
  "component_category": e.g. "microcontroller", "LDO regulator", "sensor", or null,
  "revision":       document revision / version string, or null,
  "publication_date": date as written in the document, or null"""


def metadata_messages(filename: str, first_pages_text: str) -> list[dict]:
    return [
        {"role": "system", "content": METADATA_SYSTEM},
        {"role": "user", "content": f"FILENAME: {filename}\n\nTEXT:\n{first_pages_text}"},
    ]
