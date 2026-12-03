"""
Curated component catalogue (Backend/data/components.json).

Generated from the workbook by `scripts/sheet_to_catalogue.py` as
`{"schema_version", "generated_from", "components": [...]}` (a bare list is
also accepted). Every entry is validated on
load; all problems are reported together so the teammate filling the data can
fix them in one pass.
"""

import json
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError

from Backend.app.config import get_settings
from Backend.app.schemas import Component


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


@lru_cache
def default_catalogue() -> Catalogue:
    """Cached catalogue from DATA_DIR (call `default_catalogue.cache_clear()` after edits)."""
    return load_catalogue()


def get(component_id: str) -> Component:
    """Shortcut for `default_catalogue().get(...)`."""
    return default_catalogue().get(component_id)


def by_category(category: str) -> list[Component]:
    """Shortcut for `default_catalogue().by_category(...)`."""
    return default_catalogue().by_category(category)
