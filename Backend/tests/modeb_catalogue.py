"""
Mode B test catalogue: the real catalogue plus tests/fixtures/modeb_overlay.json.

TEST DATA ONLY. The workbook has no capability/interface columns yet, so Mode B
cannot select anything from the shipped catalogue. Used by the tests and by
scripts/generate_dynamic.py until the teammate fills the workbook.
"""

import json
from pathlib import Path

from Backend.app.catalogue import Catalogue, load_catalogue
from Backend.app.schemas import Component, Spec

OVERLAY = Path(__file__).resolve().parent / "fixtures" / "modeb_overlay.json"


def modeb_catalogue(overlay: Path = OVERLAY) -> Catalogue:
    """Real parts with the overlay's fixture annotations, plus the overlay's test parts."""
    data = json.loads(overlay.read_text(encoding="utf-8"))
    components = []
    for component in load_catalogue().all():
        update = dict(data["overrides"].get(component.id, {}))
        extra_specs = update.pop("specs", {})
        specs = {**component.specs, **{name: Spec(value=value, source_field="test fixture")
                                       for name, value in extra_specs.items()}}
        components.append(Component.model_validate({**component.model_dump(), **update, "specs": specs}))
    components += [Component.model_validate(p) for p in data["parts"]]
    return Catalogue(components)
