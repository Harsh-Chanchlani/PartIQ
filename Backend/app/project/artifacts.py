"""
Artifact chain with input hashes (selective regeneration).

Fixed chain, derived from the pipeline:

    requirements → design → parts → pin_map → circuit → {checks, bom, wokwi, firmware}
    circuit + parts + checks → {block_diagram, power_tree, pin_view}   (Architecture tab views)
    explanation ← (requirements, parts, checks)

Each artifact's `input_hash` = sha256 of the canonical JSON of its DIRECT inputs
(below) plus its generator version. Electrical artifacts also include a data
fingerprint (catalogue contents, templates, recipes, firmware templates, Wokwi
map), so a catalogue edit rebuilds them. Inputs are the facts each generator
reads: e.g. `parts` sees the mode, template, capabilities, controller choice
and Wi-Fi need, never the project name, so a rename rebuilds nothing electrical;
steps after `parts` see only which part fills which role (not reasons/citations).

On regeneration every deterministic step is recomputed (milliseconds) and
compared; an artifact whose input hash (and content) equals the previous
version's is REUSED: its record is copied and its file shared. The LLM
explanation is genuinely skipped when the facts it would see are unchanged.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from Backend.app.architecture import build_views, layout_fingerprint
from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.config import get_settings
from Backend.app.design.agent import AgentState, assemble
from Backend.app.design.decompose import generate_for
from Backend.app.design.models import Decomposition
from Backend.app.llm import LLMClient
from Backend.app.pipeline import PipelineError
from Backend.app.schemas import GenerateResponse

CHAIN = ("requirements", "design", "parts", "pin_map", "circuit", "checks", "bom", "wokwi", "firmware",
         "block_diagram", "power_tree", "pin_view", "explanation")
ELECTRICAL = ("parts", "pin_map", "circuit", "checks", "bom", "wokwi", "firmware")
ARCHITECTURE = ("block_diagram", "power_tree", "pin_view")  # deterministic views of the circuit (no LLM)
EXTENSIONS = {**{t: "json" for t in CHAIN}, "explanation": "md"}
GENERATOR_VERSIONS = {t: "1" for t in CHAIN}  # bump one when its generator's output format changes
# pipeline step name (PipelineError message prefix) → the artifact it produces
STEP_ARTIFACT = {"template": "design", "blocks": "design", "select": "parts", "pins": "pin_map", "circuit": "circuit",
                 "checks": "checks", "bom": "bom", "wokwi": "wokwi", "firmware": "firmware", "explain": "explanation"}
DESIGN_PLAN_FIELDS = {"schema_version", "project_name", "description", "mode", "template_id", "controller_role",
                      "blocks", "unsupported_requirements", "assumptions", "open_questions"}
DATA_PATTERNS = ("projects/*.yaml", "recipes/*.yaml", "firmware/*", "wokwi_map.json", "capabilities.yaml")


class StoredRequirements(BaseModel):
    """What a project version is generated from (stored in project_versions.requirements)."""

    decomposition: Decomposition
    parameters: dict[str, int | float | bool | str] = Field(default_factory=dict)  # firmware overrides (Mode A)
    description: str = ""  # the user's original request
    agent: AgentState | None = None  # design-agent decisions (None for template / Mode B projects made earlier)

    @property
    def wifi(self) -> bool:
        return self.decomposition.wifi or any(b.capability == "comm.wifi" for b in self.decomposition.blocks)


# ── hashing (pure) ───────────────────────────────────────────────────────────
def canonical_json(value: Any) -> str:
    """Deterministic JSON: sorted keys, no whitespace, UTF-8."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def content_hash(content: Any) -> str:
    return hashlib.sha256(canonical_json(content).encode("utf-8")).hexdigest()


def input_hash(artifact_type: str, inputs: dict) -> str:
    """sha256 of the artifact's direct inputs plus its generator version."""
    payload = {"artifact": artifact_type, "generator_version": GENERATOR_VERSIONS[artifact_type], "inputs": inputs}
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def data_fingerprint(catalogue: Catalogue) -> str:
    """Hash of everything generators read besides their inputs: catalogue contents and data files."""
    digest = hashlib.sha256(canonical_json([c.model_dump(mode="json") for c in catalogue.all()]).encode("utf-8"))
    data_dir = get_settings().data_dir
    for pattern in DATA_PATTERNS:
        for path in sorted(data_dir.glob(pattern)):
            if path.is_file():
                digest.update(path.relative_to(data_dir).as_posix().encode())
                digest.update(path.read_bytes())
    return digest.hexdigest()


def architecture_contents(stored: StoredRequirements, result: GenerateResponse, catalogue: Catalogue) -> dict[str, Any]:
    """The three Architecture-tab views of one pipeline result (deterministic, no LLM)."""
    return build_views(result.parts, result.wiring, result.checks, catalogue, stored.wifi, result.off_catalogue)


def artifact_contents(stored: StoredRequirements, result: GenerateResponse,
                      catalogue: Catalogue | None = None) -> dict[str, Any]:
    """The content of each artifact, from one pipeline result."""
    design = result.design.model_dump(mode="json", include=DESIGN_PLAN_FIELDS) if result.design else {}
    if result.plan is not None:  # design agent: the plan and off-catalogue items belong to the design artifact
        design["plan"] = result.plan.model_dump(mode="json")
        design["off_catalogue"] = [i.model_dump(mode="json") for i in result.off_catalogue]
    return {
        "requirements": stored.model_dump(mode="json"),
        "design": design,
        "parts": [p.model_dump(mode="json") for p in result.parts],
        "pin_map": dict(result.pin_map),
        "circuit": [c.model_dump(mode="json") for c in result.wiring],
        "checks": [c.model_dump(mode="json") for c in result.checks],
        "bom": {"lines": [b.model_dump(mode="json") for b in result.bom], "total_inr": result.bom_total_inr,
                "partial": result.bom_partial},
        "wokwi": {"diagram": result.wokwi_diagram, "simulation_notes": result.simulation_notes},
        "firmware": {"files": result.firmware, "note": result.firmware_note},
        **architecture_contents(stored, result, catalogue or default_catalogue()),
        "explanation": result.explanation,
    }


def artifact_inputs(contents: dict[str, Any], stored: StoredRequirements, fingerprint: str,
                    explanation_facts: dict | None) -> dict[str, dict]:
    """The direct inputs of each artifact (what its generator reads)."""
    dec, design, wifi = stored.decomposition, contents["design"], stored.wifi
    selection = {"mode": design.get("mode"), "template_id": design.get("template_id"),
                 "capabilities": [b.capability for b in dec.blocks], "controller": dec.controller_preference,
                 "wifi": wifi}
    agent_wires: list = []
    if stored.agent is not None:  # the agent's part choices and proposed wires are generator inputs too
        agent = stored.agent
        selection["agent"] = {"controller": agent.controller_id, "template": agent.template_id,
                              "parts": [p.model_dump(mode="json", exclude={"reason"}) for p in agent.parts]}
        agent_wires = [w.model_dump(mode="json") for w in agent.wires]
    # downstream generators read which part fills which role, never the reason text or citations
    parts = [{k: p[k] for k in ("role", "component_id", "ref", "quantity")} for p in contents["parts"]]
    pin_map, circuit = contents["pin_map"], contents["circuit"]
    return {
        "requirements": {"requirements": contents["requirements"]},
        "design": {"requirements": contents["requirements"], "data": fingerprint},
        "parts": {"selection": selection, "data": fingerprint},
        "pin_map": {"parts": parts, "wifi": wifi, "data": fingerprint, "agent_wires": agent_wires},
        "circuit": {"parts": parts, "pin_map": pin_map, "data": fingerprint, "agent_wires": agent_wires},
        "checks": {"circuit": circuit, "parts": parts, "wifi": wifi, "data": fingerprint},
        "bom": {"parts": parts, "data": fingerprint},
        "wokwi": {"circuit": circuit, "parts": parts, "data": fingerprint},
        "firmware": {"pin_map": pin_map, "parts": parts, "template_id": design.get("template_id"),
                     "parameters": stored.parameters, "wifi": wifi, "data": fingerprint},
        **architecture_inputs(contents, wifi, fingerprint),
        # the explainer sees only these facts (built from requirements, parts and checks)
        "explanation": {"facts": explanation_facts},
    }


def architecture_inputs(contents: dict[str, Any], wifi: bool, fingerprint: str) -> dict[str, dict]:
    """Direct inputs of the three views: the circuit plus the facts each builder reads about it."""
    parts = [{k: p.get(k) for k in ("role", "component_id", "ref", "quantity", "provenance")} for p in contents["parts"]]
    controller = next((p["component_id"] for p in parts if p["role"] == "controller"), None)
    circuit, checks = contents["circuit"], contents["checks"]
    return {
        "block_diagram": {"circuit": circuit, "parts": parts, "checks": checks, "data": fingerprint,
                          "off_catalogue": (contents.get("design") or {}).get("off_catalogue", [])},
        "power_tree": {"circuit": circuit, "parts": parts, "checks": checks, "data": fingerprint},
        "pin_view": {"circuit": circuit, "parts": parts, "wifi": wifi, "data": fingerprint,
                     "layout": layout_fingerprint(controller)},
    }


# ── chain (pure) ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class PreviousArtifact:
    """An artifact of the version being changed."""

    input_hash: str | None
    content_hash: str | None
    storage_path: str | None
    content: Any = None  # loaded only for the explanation (to skip the LLM call)


@dataclass
class BuiltArtifact:
    artifact_type: str
    input_hash: str
    content: Any
    content_hash: str
    reused: bool
    previous: PreviousArtifact | None = None


def walk_chain(contents: dict[str, Any], inputs: dict[str, dict],
               previous: dict[str, PreviousArtifact]) -> list[BuiltArtifact]:
    """Walk the chain in order: reuse an artifact whose input hash (and content) matches the previous one."""
    built = []
    for artifact_type in CHAIN:
        ihash, chash = input_hash(artifact_type, inputs[artifact_type]), content_hash(contents[artifact_type])
        prev = previous.get(artifact_type)
        # equal inputs must give equal content; if not (a non-deterministic step), never reuse a stale file
        reused = prev is not None and prev.input_hash == ihash and prev.content_hash == chash
        built.append(BuiltArtifact(artifact_type, ihash, contents[artifact_type], chash, reused, prev if reused else None))
    return built


# ── regeneration ─────────────────────────────────────────────────────────────
class RegenerationError(Exception):
    """Generation failed; `artifact_type` is the artifact whose step failed."""

    def __init__(self, artifact_type: str, error_code: str, message: str, status_code: int = 422):
        super().__init__(message)
        self.artifact_type, self.error_code, self.message, self.status_code = artifact_type, error_code, message, status_code


@dataclass
class Regeneration:
    result: GenerateResponse
    artifacts: list[BuiltArtifact] = field(default_factory=list)

    @property
    def rebuilt(self) -> list[str]:
        return [a.artifact_type for a in self.artifacts if not a.reused]

    @property
    def reused(self) -> list[str]:
        return [a.artifact_type for a in self.artifacts if a.reused]


Generator = Callable[..., GenerateResponse]


def regenerate(stored: StoredRequirements, previous: dict[str, PreviousArtifact] | None = None,
               llm: LLMClient | None = None, catalogue: Catalogue | None = None, cite: bool = True,
               generator: Generator = generate_for) -> Regeneration:
    """Run the pipeline for `stored` and decide, artifact by artifact, what is rebuilt or reused.

    Raises RegenerationError if a step fails (nothing is stored by this function).
    """
    catalogue = catalogue or default_catalogue()
    previous = previous or {}
    captured: dict[str, dict] = {}
    prev_explanation = previous.get("explanation")

    def explanation_cache(facts: dict) -> str | None:
        captured["facts"] = facts
        if prev_explanation and prev_explanation.content is not None \
                and prev_explanation.input_hash == input_hash("explanation", {"facts": facts}):
            return prev_explanation.content
        return None

    try:
        if stored.agent is not None:
            result = assemble(stored.agent, llm, catalogue, cite=cite, description=stored.description,
                              explanation_cache=explanation_cache)
        else:
            result = generator(stored.decomposition, llm, catalogue, cite=cite, description=stored.description,
                               firmware_params=stored.parameters, explanation_cache=explanation_cache)
    except PipelineError as exc:
        step = exc.message.split(":", 1)[0].strip()
        raise RegenerationError(STEP_ARTIFACT.get(step, "design"), exc.error_code, exc.message, exc.status_code) from exc
    contents = artifact_contents(stored, result, catalogue)
    inputs = artifact_inputs(contents, stored, data_fingerprint(catalogue), captured.get("facts"))
    return Regeneration(result, walk_chain(contents, inputs, previous))
