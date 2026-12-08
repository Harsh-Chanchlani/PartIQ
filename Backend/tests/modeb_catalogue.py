"""
Mode B test catalogue: the real catalogue plus tests/fixtures/modeb_overlay.json.

TEST DATA ONLY. The shipped catalogue now has capabilities and interfaces, but the
overlay's test parts keep the Mode B tests independent of catalogue edits. Used by
the tests, by scripts/generate_dynamic.py and (opt-in, CATALOGUE_OVERLAY) by the demo.
"""

from pathlib import Path

from Backend.app.catalogue import Catalogue, apply_overlay, load_catalogue

OVERLAY = Path(__file__).resolve().parent / "fixtures" / "modeb_overlay.json"


def modeb_catalogue(overlay: Path = OVERLAY) -> Catalogue:
    """Real parts with the overlay's fixture annotations, plus the overlay's test parts."""
    return apply_overlay(load_catalogue(), overlay)
