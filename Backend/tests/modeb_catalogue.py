"""
Mode B test catalogue: a frozen copy of the catalogue plus tests/fixtures/modeb_overlay.json.

TEST DATA ONLY. The base is tests/fixtures/modeb_base_components.json (the 52-part catalogue
with 20 Tier A parts and no prices, as of the data package), not the live components.json,
so the Mode B tests stay independent of catalogue edits (tiers, prices, verification).
Used by the tests and by scripts/generate_dynamic.py.
"""

from pathlib import Path

from Backend.app.catalogue import Catalogue, apply_overlay, load_catalogue

FIXTURES = Path(__file__).resolve().parent / "fixtures"
OVERLAY = FIXTURES / "modeb_overlay.json"
BASE = FIXTURES / "modeb_base_components.json"


def modeb_catalogue(overlay: Path = OVERLAY, base: Path = BASE) -> Catalogue:
    """Frozen catalogue parts with the overlay's fixture annotations, plus the overlay's test parts."""
    return apply_overlay(load_catalogue(base), overlay)
