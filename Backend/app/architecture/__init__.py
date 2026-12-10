"""
Architecture views (Architecture tab): block diagram, power tree, pin map.

Each view is a deterministic JSON artifact built from existing project data (parts, circuit, pin map, checks,
catalogue); the LLM generates none of their structure, numbers or labels. They sit in the artifact chain after
`circuit` (see project/artifacts.py) and are rebuilt only when their inputs change.
"""

from typing import Any

from Backend.app.architecture.block_diagram import build_block_diagram
from Backend.app.architecture.common import Project
from Backend.app.architecture.pin_view import build_pin_view, layout_fingerprint
from Backend.app.architecture.power_tree import build_power_tree
from Backend.app.catalogue import Catalogue
from Backend.app.schemas import CheckResult, Connection, SelectedPart

VIEWS = ("block_diagram", "power_tree", "pin_view")


def project_of(parts: list, circuit: list, checks: list, catalogue: Catalogue, wifi: bool) -> Project:
    """A `Project` from stored artifact contents (dicts) or models."""
    return Project(
        parts=[p if isinstance(p, SelectedPart) else SelectedPart.model_validate(p) for p in parts],
        circuit=[c if isinstance(c, Connection) else Connection.model_validate(c) for c in circuit],
        checks=[c if isinstance(c, CheckResult) else CheckResult.model_validate(c) for c in checks],
        catalogue=catalogue, wifi=wifi,
    )


def build_views(parts: list, circuit: list, checks: list, catalogue: Catalogue, wifi: bool,
                off_catalogue: list | None = None) -> dict[str, Any]:
    """All three views for one project version: {block_diagram, power_tree, pin_view}."""
    project = project_of(parts, circuit, checks, catalogue, wifi)
    off = [o if isinstance(o, dict) else o.model_dump(mode="json") for o in off_catalogue or []]
    return {
        "block_diagram": build_block_diagram(project, off),
        "power_tree": build_power_tree(project),
        "pin_view": build_pin_view(project),
    }


__all__ = ["VIEWS", "build_views", "layout_fingerprint", "project_of"]
