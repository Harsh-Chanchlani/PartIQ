"""
The controlled capability list (Backend/data/capabilities.yaml).

The workbook converter validates the parts tab against the same file; the design
models and Mode B decomposition only accept ids from it.
"""

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, TypeAdapter

from Backend.app.config import get_settings


class Capability(BaseModel):
    id: str
    label: str
    description: str = ""  # shown to the LLM in Mode B; falls back to the label when empty


def capability_entries(data) -> list:
    """The entries of a capabilities file: a bare list, or {capabilities: [...]} (data package layout)."""
    if isinstance(data, dict) and isinstance(data.get("capabilities"), list):
        return data["capabilities"]
    return data


def load_capabilities(path: Path | None = None) -> list[Capability]:
    """All capabilities, in file order (default: DATA_DIR/capabilities.yaml)."""
    path = Path(path) if path else get_settings().data_dir / "capabilities.yaml"
    entries = capability_entries(yaml.safe_load(path.read_text(encoding="utf-8")))
    return TypeAdapter(list[Capability]).validate_python(entries)


@lru_cache
def capability_ids() -> frozenset[str]:
    """Ids from the default capabilities file (cached)."""
    return frozenset(c.id for c in load_capabilities())


def is_controller_feature(capability: str) -> bool:
    """comm.* capabilities are features of the controller, not separate parts."""
    return capability.startswith("comm.")
