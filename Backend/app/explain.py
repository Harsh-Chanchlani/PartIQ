"""
Final step: a beginner-friendly explanation written by the LLM from structured facts only.

The LLM gets part names, roles, the deterministic selection reasons and the
check results; nothing else. If it fails, or its text mentions a number with
a unit that is not in the facts (an invented spec), a deterministic fallback
built from the same facts is returned so the pipeline always succeeds.
"""

import json
import logging
import re
from collections.abc import Callable

from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.llm import LLMClient, LLMError, get_llm
from Backend.app.schemas import CheckResult, Requirements, SelectedPart

log = logging.getLogger(__name__)

# Given the exact facts the explainer would see, return a stored explanation to reuse (or None).
ExplanationCache = Callable[[dict], str | None]

MAX_WORDS = 250
_SPEC_NUMBER = re.compile(r"(\d+(?:\.\d+)?)\s*(mA|A|V|W|Ω|ohms?|kΩ|°C|mm|cm|ms|s)\b", re.IGNORECASE)

SYSTEM_PROMPT = f"""You explain a small electronics project to a complete beginner.
Use ONLY the facts in the JSON you are given. Write plain English, under {MAX_WORDS} words.

Structure:
1. One or two sentences on what the project does.
2. "Why each part is needed": one short line per part, based on its role and reason.
3. "Build steps": a numbered list in exactly this order: power off; place parts; wire grounds;
   wire signals; wire power; upload code; test.
4. If any check is FAIL or WARN, say plainly what it is and what to do (use its fix). If some
   checks are UNKNOWN, say that some ratings could not be confirmed.

Do not add any specification, value, part number or pin that is not in the facts.
Reply with the explanation text only."""


DYNAMIC_SYSTEM_PROMPT = f"""You explain a small electronics design to a complete beginner.
This design was assembled automatically from catalogue parts; no firmware was generated for it.
Use ONLY the facts in the JSON you are given. Write plain English, under {MAX_WORDS} words.

Structure:
1. One or two sentences on what the design does.
2. "Why each part is needed": one short line per part, based on its role and reason.
3. If "unsupported" is not empty, say plainly that these requests are not supported and were left out.
4. If "needs_review" is not empty, say plainly that a person must check these items before building.
5. If any check is FAIL or WARN, say what it is and what to do (use its fix). If some checks are
   UNKNOWN, say that some ratings could not be confirmed.
6. Say that firmware is not generated for this kind of design yet.

Do not add any specification, value, part number or pin that is not in the facts.
Reply with the explanation text only."""


def _part_facts(parts: list[SelectedPart], catalogue: Catalogue) -> list[dict]:
    return [{"ref": p.ref, "role": p.role, "name": catalogue.get(p.component_id).name, "reason": p.reason}
            for p in parts]


def _problem_facts(checks: list[CheckResult]) -> list[dict]:
    return [{"status": c.status, "message": c.message, "fix": c.fix} for c in checks if c.status in ("FAIL", "WARN")]


def build_facts(req: Requirements, parts: list[SelectedPart], checks: list[CheckResult],
                catalogue: Catalogue | None = None) -> dict:
    """The only information the LLM sees."""
    catalogue = catalogue or default_catalogue()
    return {
        "project_type": req.project_type,
        "wifi": req.wifi,
        "parts": _part_facts(parts, catalogue),
        "problems": _problem_facts(checks),
        "unconfirmed_checks": sum(c.status == "UNKNOWN" for c in checks),
    }


def build_dynamic_facts(project_name: str, wifi: bool, parts: list[SelectedPart], checks: list[CheckResult],
                        unsupported: list[str], needs_review: list[str], catalogue: Catalogue | None = None) -> dict:
    """Facts for a Mode B (dynamic) design: also what is unsupported and what needs a human."""
    catalogue = catalogue or default_catalogue()
    return {
        "project": project_name,
        "wifi": wifi,
        "parts": _part_facts(parts, catalogue),
        "problems": _problem_facts(checks),
        "unconfirmed_checks": sum(c.status == "UNKNOWN" for c in checks),
        "unsupported": unsupported,
        "needs_review": needs_review,
    }


def invented_numbers(text: str, facts_text: str) -> list[str]:
    """Number+unit mentions in `text` that do not appear in the facts."""
    allowed = {(m.group(1), m.group(2).lower()) for m in _SPEC_NUMBER.finditer(facts_text)}
    return [m.group(0) for m in _SPEC_NUMBER.finditer(text) if (m.group(1), m.group(2).lower()) not in allowed]


def fallback_explanation(facts: dict) -> str:
    """Deterministic explanation from the same facts (used when the LLM is unavailable)."""
    lines = [f"Project: {facts['project_type'].replace('_', ' ')}.", "", "Why each part is needed:"]
    lines += [f"- {p['ref']} {p['name']} ({p['role'].replace('_', ' ')}): {p['reason']}" for p in facts["parts"]]
    lines += ["", "Build steps:",
              "1. Unplug all power.",
              "2. Place the parts on the breadboard.",
              "3. Wire all the grounds together first.",
              "4. Wire the signal connections from the wiring table.",
              "5. Wire the power connections.",
              "6. Upload the sketch and open Serial Monitor at 115200 baud.",
              "7. Test the project and calibrate the settings in the README."]
    if facts["problems"]:
        lines += ["", "Check before powering up:"]
        lines += [f"- {p['status']}: {p['message']}" + (f" Fix: {p['fix']}." if p["fix"] else "") for p in facts["problems"]]
    if facts["unconfirmed_checks"]:
        lines += ["", f"{facts['unconfirmed_checks']} check(s) could not be confirmed because the catalogue is "
                      "missing some ratings; check the datasheets before powering up."]
    return "\n".join(lines)


def fallback_dynamic_explanation(facts: dict) -> str:
    """Deterministic Mode B explanation (no firmware; unsupported and review items stated plainly)."""
    lines = [f"Design: {facts['project']}.", "", "Why each part is needed:"]
    lines += [f"- {p['ref']} {p['name']} ({p['role'].replace('_', ' ')}): {p['reason']}" for p in facts["parts"]]
    if facts["unsupported"]:
        lines += ["", "Not supported (left out of this design): " + "; ".join(facts["unsupported"]) + "."]
    if facts["needs_review"]:
        lines += ["", "A person must check these before building:"] + [f"- {item}" for item in facts["needs_review"]]
    if facts["problems"]:
        lines += ["", "Check before powering up:"]
        lines += [f"- {p['status']}: {p['message']}" + (f" Fix: {p['fix']}." if p["fix"] else "") for p in facts["problems"]]
    if facts["unconfirmed_checks"]:
        lines += ["", f"{facts['unconfirmed_checks']} check(s) could not be confirmed because the catalogue is "
                      "missing some ratings; check the datasheets before powering up."]
    lines += ["", "Firmware is not generated for this kind of design yet: write or adapt the sketch yourself."]
    return "\n".join(lines)


def _llm_text(system: str, facts: dict, fixture: str, llm: LLMClient | None, fallback,
              cached: ExplanationCache | None = None) -> str:
    if cached is not None:
        reused = cached(facts)
        if reused is not None:
            return reused  # same facts as a stored version: no LLM call
    facts_text = json.dumps(facts, ensure_ascii=False)
    try:
        text = (llm or get_llm()).chat_text(system, f"FACTS:\n{facts_text}", fixture=fixture).strip()
    except LLMError as exc:
        log.warning("explanation LLM failed, using fallback: %s", exc)
        return fallback(facts)
    invented = invented_numbers(text, facts_text)
    if not text or invented:
        log.warning("explanation rejected (%s), using fallback", f"invented values {invented}" if invented else "empty")
        return fallback(facts)
    return text


def explain_dynamic(facts: dict, llm: LLMClient | None = None, fixture: str = "explain_dynamic",
                    cached: ExplanationCache | None = None) -> str:
    """LLM explanation of a Mode B design from `build_dynamic_facts`, or the deterministic fallback."""
    return _llm_text(DYNAMIC_SYSTEM_PROMPT, facts, fixture, llm, fallback_dynamic_explanation, cached)


def explain(req: Requirements, parts: list[SelectedPart], checks: list[CheckResult],
            llm: LLMClient | None = None, catalogue: Catalogue | None = None,
            cached: ExplanationCache | None = None) -> str:
    """LLM explanation from facts, or the deterministic fallback if the LLM fails or invents specs.

    `cached` may return a stored explanation for identical facts (selective regeneration).
    """
    facts = build_facts(req, parts, checks, catalogue)
    return _llm_text(SYSTEM_PROMPT, facts, f"explain_{req.project_type}", llm, fallback_explanation, cached)
