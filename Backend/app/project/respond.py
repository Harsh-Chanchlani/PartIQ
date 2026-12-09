"""
Response writer: a structured `TurnResult` → the short reply the user reads.

Qwen phrases the reply (thinking off) from the TurnResult facts only: friendly, no length cap, with the
sections "What I built", "Needs your check" (only when something does) and "Next". It must not state specs of
off-catalogue parts as facts; a reply that adds numbers not in the facts is replaced by the deterministic
template below (also used when the LLM is down, and in mock mode). The lookup trace (tools the model called,
with citations) travels with the TurnResult so the UI can show "How I decided"; hidden reasoning never does. Buttons come only from `next_actions`.
"""

import json
import logging
from typing import Literal

from pydantic import BaseModel, Field

from Backend.app.explain import invented_numbers
from Backend.app.llm import LLMClient, LLMError, get_llm

log = logging.getLogger(__name__)


class NextAction(BaseModel):
    """A suggested follow-up shown as a button. kind=send posts `message` to this project; new_project starts one."""

    label: str = Field(max_length=60)
    message: str = Field(max_length=400)
    kind: Literal["send", "new_project"] = "send"


class LabelledPart(BaseModel):
    ref: str
    name: str
    label: str  # VERIFIED | AI_PROPOSED | AI_SUGGESTED


class TurnResult(BaseModel):
    intent: str  # create | change | question | report_problem | improve | new_project | clarify
    done: list[str] = Field(default_factory=list)  # what was done this turn, plain English
    version: int | None = None
    status: str | None = None  # COMPLETED | NEEDS_HUMAN_REVIEW
    parts: list[LabelledPart] = Field(default_factory=list)
    needs_check: list[str] = Field(default_factory=list)  # missing / unverified items
    assumption: str | None = None
    answer: str | None = None  # for questions: the grounded answer (already written)
    question: str | None = None  # for clarifications
    next_steps: list[NextAction] = Field(default_factory=list)
    lookups: list[str] = Field(default_factory=list)  # what the model looked up, with [file p.N] citations
    trace: list[dict] = Field(default_factory=list, exclude=True)  # full tool trace (stored, not sent to the writer)
    evidence_text: str = Field(default="", exclude=True)  # raw lookup results: numbers in them are not "invented"
    served_by: dict | None = Field(default=None, exclude=True)  # which LLM answered (stored on the message)


SYSTEM = f"""You write the assistant's chat reply for an electronics design tool, for a beginner.
Use ONLY the facts in the JSON. Friendly, plain English, as long as the facts need. Sections, each a short
bold heading followed by bullet points:
**What I built** (or **What I did** when nothing was built): from "done", plus the version number and whether the
design is complete or needs review ("status"). Mention "assumption" if present.
**Needs your check**: ONLY if "needs_check" is not empty; summarise the items (AI-suggested parts must be verified
before buying).
**Next**: one line pointing to the buttons in "next_steps" (do not invent other actions).
"lookups" are catalogue and datasheet checks you made; mention a datasheet fact only together with its citation
written exactly as in the facts, e.g. [file.pdf p.2].
Never state specifications (voltages, currents, sizes) that are not in the facts. No greetings, no sign-off."""


def template_reply(turn: TurnResult) -> str:
    """Deterministic reply from the same facts (fallback)."""
    if turn.intent == "clarify" and turn.question:
        return turn.question
    lines: list[str] = []
    if turn.answer:
        lines.append(turn.answer)
    if turn.done:
        lines.append("**What I built**" if turn.version else "**What I did**")
        lines += [f"- {d}" for d in turn.done]
        if turn.version:
            state = "complete" if turn.status == "COMPLETED" else "saved, but it needs your review"
            lines.append(f"- Version {turn.version} is {state}.")
    if turn.assumption:
        lines.append(f"- Assumption: {turn.assumption}")
    if turn.needs_check:
        lines.append("**Needs your check**")
        lines += [f"- {item}" for item in turn.needs_check]
    if turn.next_steps:
        lines.append("**Next**")
        lines.append("- " + " · ".join(a.label for a in turn.next_steps))
    return "\n".join(lines) or "Done."


def write_reply(turn: TurnResult, llm: LLMClient | None = None) -> str:
    """Qwen-phrased reply (thinking off), or the template if the LLM fails or adds facts."""
    if turn.intent == "clarify" or (turn.answer and not turn.done):
        return template_reply(turn)  # questions and answers are already written text
    llm = llm or get_llm()
    if llm.settings.llm_mode == "mock":
        return template_reply(turn)  # offline: the facts themselves beat one canned text for every turn
    facts = json.dumps(turn.model_dump(exclude_none=True), ensure_ascii=False)
    try:
        text = llm.chat_text(SYSTEM, f"FACTS:\n{facts}", fixture="respond").strip()
    except LLMError as exc:
        log.warning("reply writer failed, using template: %s", exc)
        return template_reply(turn)
    invented = invented_numbers(text, facts + "\n" + turn.evidence_text)
    if not text or invented:
        log.info("reply rejected (invented=%s): using template", invented)
        return template_reply(turn)
    return text


def default_actions(status: str | None, needs_check: list[str]) -> list[NextAction]:
    """Follow-up buttons for a stored design (never hardcoded in the frontend)."""
    actions = []
    if needs_check:
        actions.append(NextAction(label="Fix the open issues", message="Fix the open issues in this design."))
    actions.append(NextAction(label="Explain how it works", message="How does this design work, step by step?"))
    if status == "COMPLETED" or not needs_check:
        actions.append(NextAction(label="Make it better", message="Make it better."))
    return actions[:3]
