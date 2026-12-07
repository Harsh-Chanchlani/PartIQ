"""
Curated component catalogue (Backend/data/components.json).

Generated from the workbook by `scripts/sheet_to_catalogue.py` as
`{"schema_version", "generated_from", "components": [...]}` (a bare list is
also accepted). Every entry is validated on
load; all problems are reported together so the teammate filling the data can
fix them in one pass.

Tiers: only Tier A parts are auto-selected for circuits (`by_capability`,
selector). Tier B parts appear in `search` and `tree` flagged `partial_data`;
Tier C parts are not listed.
"""

import json
import logging
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError

from Backend.app.config import BACKEND_DIR, get_settings
from Backend.app.schemas import Component, ComponentSummary, Spec

log = logging.getLogger(__name__)

LISTED_TIERS = ("A", "B")  # tiers shown in search and the parts tree


def selectable(component: Component) -> bool:
    """THE guard for automatic selection (selector, Mode A, Mode B): Tier A catalogue parts only.

    Parts created from uploaded datasheets (origin "upload") are never selectable, whatever their tier.
    """
    return component.tier == "A" and component.origin == "catalogue"
NO_SUBCATEGORY = "general"


class CatalogueError(ValueError):
    """components.json is missing, malformed or contains invalid entries."""


class Catalogue:
    """Read-only lookup over validated components."""

    def __init__(self, components: list[Component]):
        self._by_id = {c.id: c for c in components}

    def get(self, component_id: str) -> Component:
        """Return the component with this id, or raise KeyError."""
        try:
            return self._by_id[component_id]
        except KeyError:
            raise KeyError(f"Unknown component id: {component_id!r}") from None

    def by_category(self, category: str) -> list[Component]:
        """All components in `category` (case-insensitive), in file order."""
        return [c for c in self._by_id.values() if c.category.lower() == category.lower()]

    def all(self) -> list[Component]:
        return list(self._by_id.values())

    def by_capability(self, capability: str, tier: str | None = "A") -> list[Component]:
        """Components offering `capability` (e.g. "sense.temperature") in `tier` (None = any tier), file order."""
        return [c for c in self._by_id.values()
                if capability in c.capabilities and (tier is None or c.tier == tier)
                and (tier != "A" or selectable(c))]

    def search(self, text: str, limit: int = 50, extra: list[Component] | None = None) -> list[ComponentSummary]:
        """Tier A and B parts whose name, part number or family contain every word of `text`.

        Case-insensitive; Tier A first, then file order. Tier B results carry `partial_data=True`.
        `extra` (uploaded parts, Tier B) is searched after the catalogue.
        """
        words = text.lower().split()
        if not words:
            return []
        hits = []
        for index, c in enumerate([*self._by_id.values(), *(extra or [])]):
            if c.tier not in LISTED_TIERS:
                continue
            haystack = " ".join(filter(None, (c.name, c.part_number, c.family_id))).lower()
            if all(word in haystack for word in words):
                hits.append((c.tier, index, c))
        return [ComponentSummary.of(c) for _, _, c in sorted(hits, key=lambda h: h[:2])[:limit]]

    def tree(self, extra: list[Component] | None = None) -> dict[str, dict[str, dict[str, list[ComponentSummary]]]]:
        """category → subcategory → family → components (Tier A and B, file order; `extra` last).

        A part without a subcategory goes under "general"; without a family_id it is its own family.
        """
        tree: dict[str, dict[str, dict[str, list[ComponentSummary]]]] = {}
        for c in [*self._by_id.values(), *(extra or [])]:
            if c.tier not in LISTED_TIERS:
                continue
            families = tree.setdefault(c.category, {}).setdefault(c.subcategory or NO_SUBCATEGORY, {})
            families.setdefault(c.family_id or c.id, []).append(ComponentSummary.of(c))
        return tree

    def __len__(self) -> int:
        return len(self._by_id)


def load_catalogue(path: Path | None = None) -> Catalogue:
    """Load and validate the catalogue (default: DATA_DIR/components.json)."""
    path = Path(path) if path else get_settings().data_dir / "components.json"
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CatalogueError(f"Catalogue not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise CatalogueError(f"{path.name} is not valid JSON: {exc}") from exc
    if isinstance(entries, dict):  # generator output: {"schema_version", "generated_from", "components"}
        entries = entries.get("components")
    if not isinstance(entries, list):
        raise CatalogueError(f"{path.name} must be a list of components or an object with a 'components' list")

    components, errors, seen = [], [], set()
    for index, entry in enumerate(entries):
        label = entry.get("id", f"#{index}") if isinstance(entry, dict) else f"#{index}"
        try:
            component = Component.model_validate(entry)
        except ValidationError as exc:
            errors.append(f"{label}: {exc}")
            continue
        if component.id in seen:
            errors.append(f"{label}: duplicate id")
            continue
        seen.add(component.id)
        components.append(component)
    if errors:
        raise CatalogueError(f"{len(errors)} invalid catalogue entr{'y' if len(errors) == 1 else 'ies'}:\n" + "\n".join(errors))
    return Catalogue(components)


def apply_overlay(catalogue: Catalogue, path: Path) -> Catalogue:
    """DEMO/TEST ONLY: {"overrides": {id: {field: value, "specs": {name: value}}}, "parts": [...]}.

    Overrides add fields to copies of existing parts (added specs are unverified, source "overlay");
    `parts` are appended. components.json itself is never touched.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    components = []
    for component in catalogue.all():
        update = dict(data.get("overrides", {}).get(component.id, {}))
        extra = update.pop("specs", {})
        specs = {**component.specs, **{k: Spec(value=v, source_field="overlay") for k, v in extra.items()}}
        components.append(Component.model_validate({**component.model_dump(), **update, "specs": specs}))
    components += [Component.model_validate(p) for p in data.get("parts", [])]
    return Catalogue(components)


def overlay_path() -> Path | None:
    """The configured demo overlay (relative paths are under Backend/), or None."""
    path = get_settings().catalogue_overlay
    return None if path is None else path if path.is_absolute() else BACKEND_DIR / path


@lru_cache
def default_catalogue() -> Catalogue:
    """Cached catalogue from DATA_DIR (call `default_catalogue.cache_clear()` after edits).

    With CATALOGUE_OVERLAY set (demo only) the overlay is applied on top.
    """
    catalogue = load_catalogue()
    overlay = overlay_path()
    if overlay is not None:
        log.warning("DEMO catalogue overlay active: %s (test data on top of components.json)", overlay.name)
        catalogue = apply_overlay(catalogue, overlay)
    return catalogue


def get(component_id: str) -> Component:
    """Shortcut for `default_catalogue().get(...)`."""
    return default_catalogue().get(component_id)


def by_category(category: str) -> list[Component]:
    """Shortcut for `default_catalogue().by_category(...)`."""
    return default_catalogue().by_category(category)


def by_capability(capability: str, tier: str | None = "A") -> list[Component]:
    """Shortcut for `default_catalogue().by_capability(...)`."""
    return default_catalogue().by_capability(capability, tier)


def search(text: str, limit: int = 50) -> list[ComponentSummary]:
    """Shortcut for `default_catalogue().search(...)`."""
    return default_catalogue().search(text, limit)


def tree() -> dict[str, dict[str, dict[str, list[ComponentSummary]]]]:
    """Shortcut for `default_catalogue().tree()`."""
    return default_catalogue().tree()
