"""
Conversation intent: what does this message in an existing project want?

    change | question | report_problem | improve | new_project

Qwen always sees the CURRENT project state (plan, parts with labels, wiring summary, checks, open issues), not
just the chat. Classification is think → structured. Simple, informal and Hinglish messages are expected.
A clarifying question is never asked twice in a row: after one, the next message is acted on with the most
reasonable reading and the assumption is stated.
"""

import json
import logging
from typing import Literal

from pydantic import BaseModel, Field

import re

from Backend.app.config import get_settings
from Backend.app.design.agent import Budget
from Backend.app.design.tools import ToolBox, think_with_tools
from Backend.app.llm import LLMClient, LLMError, get_llm
from Backend.app.requirements import format_history

log = logging.getLogger(__name__)

IntentKind = Literal["change", "question", "report_problem", "improve", "new_project"]


class Intent(BaseModel):
    kind: IntentKind
    restated: str = Field(default="", max_length=400)  # the request in plain English
    assumption: str | None = Field(default=None, max_length=300)  # how an unclear message was read
    clarification_question: str | None = Field(default=None, max_length=300)  # only if truly impossible to act


SYSTEM = """You classify ONE user message sent inside an existing electronics project.

Kinds:
- change: the user wants the design changed (add/remove/swap a part or function, power, Wi-Fi, behaviour, name).
- question: the user asks about the current design (why, how, what, how much current, which pin); nothing changes.
- report_problem: the user says something is wrong or missing ("doesn't work", "no wiring", "LED not glowing").
- improve: the user asks to make it better, cheaper, safer, more reliable, without a specific change.
- new_project: the user describes a different, unrelated device to build.

Also write "restated": the request in one plain English sentence (translate Hinglish/informal language).
Ask "clarification_question" ONLY if you cannot act at all; otherwise pick the most reasonable reading and put it in
"assumption". Low-voltage DC only: a request to wire mains is still a "change", the designer handles safety.

Examples:
- "isme wifi hata do" → change ("Remove Wi-Fi from the design.")
- "use arduino instead" → change
- "pump kitna current leta hai?" → question ("How much current does the pump draw?")
- "why did you pick this sensor" → question
- "ye kaam nahi kar raha, LED nahi jal rahi" → report_problem ("The LED does not light up.")
- "there's no wiring output" → report_problem
- "make it better" / "isko aur accha banao" → improve
- "ab ek smart dustbin banao" (in a plant project) → new_project"""


def classify(message: str, state_summary: dict, history: list[dict] | None = None, llm: LLMClient | None = None,
             forbid_question: bool = False, fixture: str = "intent") -> Intent:
    """Message + current project state → Intent (think, then structured)."""
    llm = llm or get_llm()
    transcript = format_history(history or [])
    user = (f"CURRENT PROJECT STATE:\n{json.dumps(state_summary, ensure_ascii=False, default=str)}\n\n"
            + (f"RECENT CHAT:\n{transcript}\n\n" if transcript else "") + f"MESSAGE:\n{message}")
    if forbid_question:
        user += "\n\nYou already asked a clarifying question last turn: do NOT ask another. Act on the best reading."
    notes = ""
    try:
        notes = llm.think(SYSTEM, user + "\n\nDecide what the user wants, then state it briefly.",
                          fixture="intent_think", max_tokens=min(1024, get_settings().agent_think_max_tokens)).text
    except LLMError as exc:
        log.warning("intent thinking skipped: %s", exc)
    intent = llm.structured(SYSTEM, user + (f"\n\nYOUR NOTES:\n{notes[-1500:]}" if notes else "")
                            + "\n\nOutput the classification as JSON.", Intent, fixture=fixture)
    if forbid_question and intent.clarification_question:
        intent = intent.model_copy(update={
            "assumption": intent.assumption or f"I read this as: {intent.restated or message}",
            "clarification_question": None})
    return intent


class ImproveOption(BaseModel):
    label: str = Field(max_length=60)  # button text
    instruction: str = Field(max_length=300)  # the change to apply if chosen


class ImproveDecision(BaseModel):
    """How to answer report_problem / improve: apply the best fix, or offer up to 3 options."""

    apply: bool
    instruction: str = Field(default="", max_length=400)  # the change to apply when apply=true
    rewire: bool = False  # re-propose all wiring (e.g. missing or unresolved wires)
    rationale: str = Field(default="", max_length=400)
    options: list[ImproveOption] = Field(default_factory=list, max_length=3)


IMPROVE_SYSTEM = """You review an existing low-voltage DC electronics design and decide how to fix or improve it.

You get the project state and a review list (unresolved wires, FAIL/WARN/UNKNOWN checks, AI-suggested parts,
power concerns). If one fix is clearly an improvement, set apply=true and write the change as an instruction for
the designer (e.g. "add a 220 ohm resistor in series with the LED", "power the PIR from 5 V", "re-propose the
wiring for every part"). Set rewire=true when wiring is missing or unresolved. If several equally valid options
exist (different trade-offs), set apply=false and give at most 3 options with short button labels.
Never suggest mains wiring."""


def decide_improvement(message: str, state_summary: dict, review: list[str], llm: LLMClient | None = None,
                       tools: ToolBox | None = None, budget: Budget | None = None) -> ImproveDecision:
    llm, budget = llm or get_llm(), budget or Budget()
    user = (f"CURRENT PROJECT STATE:\n{json.dumps(state_summary, ensure_ascii=False, default=str)}\n\n"
            f"REVIEW:\n" + ("\n".join(f"- {r}" for r in review) or "- nothing flagged") + f"\n\nUSER SAID:\n{message}")
    notes = ""
    try:
        prompt = user + "\n\nThink about the best fix (look parts up if it helps), then summarise it."
        if tools is not None:
            notes = think_with_tools(llm, IMPROVE_SYSTEM, prompt, tools, "improve", budget, "improve_think",
                                     max_tokens=get_settings().agent_think_max_tokens)
            evidence = tools.evidence("improve")
            notes += f"\n\nLOOKUPS:\n{evidence}" if evidence else ""
        else:
            notes = llm.think(IMPROVE_SYSTEM, prompt, fixture="improve_think",
                              max_tokens=get_settings().agent_think_max_tokens).text
    except LLMError as exc:
        log.warning("improve thinking skipped: %s", exc)
    return llm.structured(IMPROVE_SYSTEM, user + (f"\n\nYOUR NOTES:\n{notes[-1500:]}" if notes else "")
                          + "\n\nOutput the decision as JSON.", ImproveDecision, fixture="improve")


ANSWER_SYSTEM = """You answer a question about the user's current electronics project, in plain friendly English,
as fully as the question needs. Use the project state and what you look up: catalogue records (get_part,
search_parts) and datasheet passages (ask_datasheet). For a factual question about a part, look it up in its
datasheet and cite the page as [file p.N] right after the fact. Catalogue specs come first; use datasheet facts
freely to explain and compare, citing them. If you cannot find the answer, say so and suggest what to check. Never invent specifications.
Your final reply is the answer shown to the user (markdown is fine: short paragraphs, bullet points)."""

_CITATION = re.compile(r"\[([^\[\]]+?\.pdf)\s+p\.?\s*(\d+)\]", re.IGNORECASE)


def keep_known_citations(text: str, tools: ToolBox) -> str:
    """Remove [file p.N] markers the lookups cannot back (strict: page never retrieved; relaxed: file never
    looked up), so a reply never points at a datasheet nobody read."""
    return _CITATION.sub(lambda m: m.group(0) if tools.citation_ok(m.group(1), int(m.group(2))) else "", text)


def answer_question(message: str, state_summary: dict, llm: LLMClient | None = None, tools: ToolBox | None = None,
                    budget: Budget | None = None) -> str:
    llm, budget = llm or get_llm(), budget or Budget()
    user = f"PROJECT STATE:\n{json.dumps(state_summary, ensure_ascii=False, default=str)}\n\nQUESTION:\n{message}"
    if tools is None:
        return llm.chat_text(ANSWER_SYSTEM, user, fixture="answer").strip()
    text = think_with_tools(llm, ANSWER_SYSTEM, user, tools, "answer", budget, "answer_think",
                            max_tokens=get_settings().agent_think_max_tokens).strip()
    text = re.sub(r"^\s*CONFLICT:.*$", "", text, flags=re.MULTILINE).strip()
    return keep_known_citations(text, tools)
