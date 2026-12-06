"""
The fixed ProtoPilot pipeline (no agent, no tool calling):

requirements → template → select_parts → assign_pins → build_circuit → run_checks
→ render_firmware → build_wokwi_diagram → build_bom → explain

Every step is timed and logged. Only the explanation uses the LLM, and it has
a deterministic fallback, so generation succeeds without the HPC.
"""

import logging
import time
from contextlib import contextmanager

from Backend.app.bom import build_bom
from Backend.app.capabilities import load_capabilities
from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.circuit import CircuitError, build_circuit, pin_needs, unknown_pins
from Backend.app.design.models import ComponentRole, FunctionalBlock, HardwareDesign, compute_status
from Backend.app.explain import ExplanationCache, explain
from Backend.app.firmware import FirmwareError, render_firmware
from Backend.app.llm import LLMClient
from Backend.app.pins import PinAssignmentError, assign_pins
from Backend.app.projects import ProjectTemplate, TemplateError, get_template
from Backend.app.rules import run_checks
from Backend.app.schemas import CheckResult, Connection, GenerateResponse, Requirements, SelectedPart
from Backend.app.selector import SelectionError, budget_note, select_parts
from Backend.app.wokwi import WokwiError, build_wokwi_diagram

log = logging.getLogger(__name__)


class PipelineError(Exception):
    """A generation step failed; carries an API error code and HTTP status."""

    def __init__(self, error_code: str, message: str, status_code: int):
        super().__init__(message)
        self.error_code, self.message, self.status_code = error_code, message, status_code


# exception type → (error_code, HTTP status); user-fixable problems are 422
ERRORS = {
    SelectionError: ("no_matching_parts", 422),
    PinAssignmentError: ("pin_assignment_failed", 422),
    TemplateError: ("template_error", 500),
    CircuitError: ("circuit_error", 500),
    FirmwareError: ("firmware_error", 500),
    WokwiError: ("wokwi_error", 500),
}


@contextmanager
def _step(name: str, timings: dict[str, float]):
    start = time.perf_counter()
    try:
        yield
    except tuple(ERRORS) as exc:
        code, status = ERRORS[type(exc)]
        log.warning("step %s failed: %s", name, exc)
        raise PipelineError(code, f"{name}: {exc}", status) from exc
    finally:
        timings[name] = round((time.perf_counter() - start) * 1000, 1)
        log.info("step %-10s %8.1f ms", name, timings[name])


def template_design(req: Requirements, template: ProjectTemplate, parts: list[SelectedPart], wiring: list[Connection],
                    pin_map: dict[str, str], checks: list[CheckResult], catalogue: Catalogue,
                    firmware_generated: bool) -> HardwareDesign:
    """The design IR for a Mode A result (built from the outputs; changes none of them)."""
    roles = [ComponentRole(role_id=p.role, ref=p.ref, interface=catalogue.get(p.component_id).interface,
                           category=catalogue.get(p.component_id).category, selected_component_id=p.component_id,
                           candidates=[p.component_id, *p.alternatives], selection_status="SELECTED",
                           evidence=p.citations) for p in parts]
    labels = {c.id: c.label for c in load_capabilities()}
    caps = [c for c in template.capabilities if req.wifi or c != "comm.wifi"]
    blocks = [FunctionalBlock(id=c.split(".", 1)[1], label=labels.get(c, c), capability=c) for c in caps]
    return HardwareDesign(
        project_name=template.name, description="; ".join(req.notes), mode="template", template_id=req.project_type,
        blocks=blocks, roles=roles, connections=wiring, pin_map=pin_map, open_questions=list(req.missing_questions),
        status=compute_status(roles, wiring, checks, firmware_generated),
    )


def generate(req: Requirements, llm: LLMClient | None = None, catalogue: Catalogue | None = None,
             cite: bool = True, firmware_params: dict | None = None,
             explanation_cache: ExplanationCache | None = None) -> GenerateResponse:
    """Run the whole pipeline for `req` and return everything the UI shows.

    `firmware_params` overrides the template's firmware parameters (keys it already has);
    `explanation_cache` lets a stored project reuse an explanation for identical facts.
    """
    catalogue = catalogue or default_catalogue()
    t: dict[str, float] = {}
    with _step("template", t):
        template = get_template(req.project_type)
    with _step("select", t):
        parts = select_parts(req, template, catalogue, cite=cite)
        controller_part = next(p for p in parts if p.role == "controller")
        controller = catalogue.get(controller_part.component_id)
    with _step("pins", t):
        pin_map = assign_pins(controller, pin_needs(template, parts, controller), req.wifi)
    with _step("circuit", t):
        wiring = build_circuit(template, parts, pin_map, catalogue)
    with _step("checks", t):
        by_ref = {p.ref: catalogue.get(p.component_id) for p in parts}
        checks = run_checks(wiring, by_ref, {"wifi": req.wifi, "controller_ref": controller_part.ref})
    with _step("firmware", t):
        params = {**template.firmware_params,
                  **{k: v for k, v in (firmware_params or {}).items() if k in template.firmware_params}}
        firmware = render_firmware(template.firmware_template, pin_map, params, req.wifi, controller.id)
    with _step("wokwi", t):
        diagram, simulation_notes = build_wokwi_diagram(parts, wiring, controller.id, catalogue)
    with _step("bom", t):
        bom, total, partial = build_bom(parts, catalogue)
    with _step("explain", t):
        explanation = explain(req, parts, checks, llm=llm, catalogue=catalogue, cached=explanation_cache)

    design = template_design(req, template, parts, wiring, pin_map, checks, catalogue, bool(firmware))
    notes = [n for n in [budget_note(req, parts, catalogue)] if n]
    notes += [f"Catalogue gap: {gap}" for gap in unknown_pins(wiring, parts, catalogue)]
    t["total"] = round(sum(v for k, v in t.items()), 1)
    log.info("generated %s in %.0f ms", req.project_type, t["total"])
    return GenerateResponse(
        project_type=req.project_type, parts=parts, bom=bom, bom_total_inr=total, bom_partial=partial,
        pin_map=pin_map, wiring=wiring, checks=checks, firmware=firmware, wokwi_diagram=diagram,
        simulation_notes=simulation_notes, explanation=explanation, questions=req.missing_questions,
        notes=notes, timings_ms=t, mode="template", design=design,
    )
