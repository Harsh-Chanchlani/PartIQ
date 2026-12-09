"""
Mode routing and decomposition: chat → `Decomposition` → Mode A or Mode B.

The LLM only picks from enums built here at runtime: the capabilities that at
least one Tier A part provides, and the three template ids. The JSON schema is
passed to vLLM structured output in live mode and validated with Pydantic in
both modes (one retry on invalid output, in `LLMClient.chat_json`). Anything the
user wants that no capability covers goes to `unsupported`.

Routing: a matching template whose capabilities include every requested
capability runs the existing Mode A pipeline unchanged; everything else is Mode B.
"""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, Field, create_model

from Backend.app.capabilities import load_capabilities
from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.design.dynamic import generate_dynamic
from Backend.app.design.models import DecomposedBlock, Decomposition, DesignStatus
from Backend.app.explain import ExplanationCache
from Backend.app.llm import LLMClient, get_llm
from Backend.app.pipeline import generate
from Backend.app.projects import get_template
from Backend.app.requirements import MAX_QUESTIONS, apply_rules, build_user_prompt
from Backend.app.schemas import GenerateResponse, ProjectType, Requirements

DEFAULT_FIXTURE = "decompose_plant_monitor"
TEMPLATE_IDS: tuple[ProjectType, ...] = ("irrigation", "water_level_alarm", "motion_light")


def offered_capabilities(catalogue: Catalogue | None = None) -> list[str]:
    """Capability ids (capabilities.yaml order) that at least one Tier A part provides."""
    catalogue = catalogue or default_catalogue()
    return [c.id for c in load_capabilities() if catalogue.by_capability(c.id, tier="A")]


def reply_schema(capabilities: list[str]) -> type[BaseModel]:
    """The Decomposition schema with `capability` restricted to `capabilities`."""
    if capabilities:
        block = create_model("Block", label=(str, Field(min_length=1, max_length=120)),
                             capability=(Literal[tuple(capabilities)], ...))
        blocks = (list[block], Field(default_factory=list))
    else:  # nothing in the catalogue offers a capability yet: every wish is unsupported
        blocks = (Annotated[list[DecomposedBlock], Field(max_length=0)], Field(default_factory=list))
    return create_model("DecompositionReply", __base__=Decomposition, blocks=blocks)


def system_prompt(capabilities: list[str]) -> str:
    labels = {c.id: f"{c.label}: {c.description}" if c.description else c.label for c in load_capabilities()}
    caps = "\n".join(f"- {c}: {labels[c]}" for c in capabilities) or "- (none available)"
    templates = "\n".join(f"- {t}: {get_template(t).name} ({', '.join(get_template(t).capabilities)})"
                          for t in TEMPLATE_IDS)
    return f"""You split a student's low-voltage DC electronics idea into functional blocks.

Available capabilities (the ONLY values allowed for blocks[].capability):
{caps}

Verified template projects (matches_template):
{templates}

Rules:
1. One block per thing the user wants, with a short label and one capability from the list. Two plants with
   two sensors are two blocks.
2. Anything the user wants that no listed capability covers goes to "unsupported" as a short phrase
   (e.g. "detect gas"). Never force it into a different capability. Mains-powered loads are unsupported.
3. matches_template: the template id only if the idea is that project; otherwise null.
4. wifi: true only for phone/app/internet/notifications/remote control. controller_preference only if stated.
5. power, budget_inr: only if stated. project_name: a short name for the idea.
6. questions: at most {MAX_QUESTIONS}, only about facts that change the design. If the user says "you decide", none.
7. Never name parts, pins, voltages or other specifications.

Output ONLY one JSON object matching the schema."""


def decompose(message: str, history: list[dict] | None = None, llm: LLMClient | None = None,
              catalogue: Catalogue | None = None, fixture: str = DEFAULT_FIXTURE) -> Decomposition:
    """Chat → validated Decomposition (capabilities restricted to what Tier A parts offer)."""
    capabilities = offered_capabilities(catalogue)
    schema = reply_schema(capabilities)
    reply = (llm or get_llm()).chat_json(system_prompt(capabilities), build_user_prompt(message, history or []),
                                         schema, fixture=fixture, structured=True)
    dec = Decomposition.model_validate(reply.model_dump())
    wifi = dec.wifi or any(b.capability == "comm.wifi" for b in dec.blocks)
    return dec.model_copy(update={
        "wifi": wifi,
        "controller_preference": dec.controller_preference or ("esp32" if wifi else None),
        "questions": dec.questions[:MAX_QUESTIONS],
        "unsupported": list(dict.fromkeys(dec.unsupported)),
    })


def route(dec: Decomposition) -> ProjectType | None:
    """The template to run (Mode A), or None for Mode B."""
    if dec.matches_template is None:
        return None
    covered = set(get_template(dec.matches_template).capabilities)
    return dec.matches_template if {b.capability for b in dec.blocks} <= covered else None


def _template_requirements(dec: Decomposition, template_id: ProjectType, message: str,
                           history: list[dict]) -> Requirements:
    req = Requirements(project_type=template_id, controller=dec.controller_preference, wifi=dec.wifi,
                       power=dec.power, budget_inr=dec.budget_inr, notes=[], missing_questions=[])
    return apply_rules(req, message, history)


def generate_for(dec: Decomposition, llm: LLMClient | None = None, catalogue: Catalogue | None = None,
                 cite: bool = True, description: str = "", message: str = "", history: list[dict] | None = None,
                 explain_fixture: str = "explain_dynamic", firmware_params: dict | None = None,
                 explanation_cache: ExplanationCache | None = None) -> GenerateResponse:
    """Route a decomposition and run Mode A (template, unchanged) or Mode B (dynamic)."""
    catalogue = catalogue or default_catalogue()
    template_id = route(dec)
    if template_id is None:
        return generate_dynamic(dec, llm, catalogue, cite=cite, description=description,
                                explain_fixture=explain_fixture, explanation_cache=explanation_cache)
    req = _template_requirements(dec, template_id, message, history or [])
    result = generate(req, llm, catalogue, cite=cite, firmware_params=firmware_params,
                      explanation_cache=explanation_cache)
    if not dec.unsupported:
        return result
    note = "Not supported (no catalogue part offers this): " + "; ".join(dec.unsupported) + "."
    design = result.design.model_copy(update={"unsupported_requirements": dec.unsupported}) if result.design else None
    return result.model_copy(update={"unsupported": dec.unsupported, "notes": [*result.notes, note], "design": design})


def design_from_chat(message: str, history: list[dict] | None = None, llm: LLMClient | None = None,
                     catalogue: Catalogue | None = None, fixture: str = DEFAULT_FIXTURE,
                     cite: bool = True) -> tuple[Decomposition, GenerateResponse | None]:
    """Decompose, then run Mode A or Mode B. Returns (decomposition, None) while questions are open."""
    history = history or []
    catalogue = catalogue or default_catalogue()
    dec = decompose(message, history, llm, catalogue, fixture)
    if dec.questions:
        return dec, None
    return dec, generate_for(dec, llm, catalogue, cite=cite, description=message, message=message, history=history,
                             explain_fixture=fixture.replace("decompose_", "explain_", 1))


def clarification(dec: Decomposition) -> dict:
    """API body while questions are open."""
    return {"status": DesignStatus.NEEDS_CLARIFICATION.value, "questions": dec.questions,
            "decomposition": json.loads(dec.model_dump_json())}
