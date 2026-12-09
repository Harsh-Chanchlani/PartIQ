"""
Catalogue context pack: every catalogue part as one compact text line, for the design agent's prompts.

    id | name | tier | category | caps: … | if: … | supply: 3.0-5.5V | logic: 3.3V | i2c: 0x76 | I: 15mA | pins: …

Tier A and Tier B parts from components.json plus uploaded parts (Tier B, unreviewed). Only
values the catalogue has are printed; unknown fields are left out, never filled in. The pack is
cached and rebuilt when components.json (or the overlay) changes or the uploaded parts change.
Budget: about 6k tokens (~24k characters); pin lists are shortened first if a big catalogue
exceeds it.
"""

import logging
import threading

from Backend.app.catalogue import Catalogue, default_catalogue, overlay_path
from Backend.app.config import get_settings
from Backend.app.rules import LOAD_CURRENT, current_ma
from Backend.app.schemas import Component

log = logging.getLogger(__name__)

MAX_CHARS = 24_000  # ≈ 6k tokens
HEADER = ("Columns: id | name | tier (A = complete data, B = partial data, U = uploaded/unreviewed) | category | "
          "caps (capabilities) | if (interface) | supply V | logic/signal V | i2c address | current | "
          "pins as NAME(kind)")
_lock = threading.Lock()
_cache: dict[str, object] = {"key": None, "text": None}


def _num(component: Component, *names: str) -> float | None:
    for name in names:
        spec = component.specs.get(name)
        value = spec.value if spec else None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def part_line(c: Component, max_pins: int | None = None) -> str:
    tier = "U" if c.origin == "upload" else c.tier
    fields = [c.id, c.name, tier, c.category]
    if c.capabilities:
        fields.append("caps: " + ",".join(c.capabilities))
    if c.interface:
        fields.append(f"if: {c.interface}")
    low = _num(c, "supply_min", "module_supply_min", "vin_min", "chip_supply_min", "logic_supply_min")
    high = _num(c, "supply_max", "module_supply_max", "vin_max", "chip_supply_max", "logic_supply_max")
    if low is not None or high is not None:
        fields.append(f"supply: {'' if low is None else f'{low:g}'}-{'' if high is None else f'{high:g}'}V")
    logic = _num(c, "logic_voltage")
    if logic is not None:
        fields.append(f"logic: {logic:g}V")
    if c.signal_voltage is not None:
        fields.append(f"signal: {c.signal_voltage:g}V")
    if c.i2c_address:
        fields.append(f"i2c: {c.i2c_address}")
    current = current_ma(c, LOAD_CURRENT)
    if current is not None:
        fields.append(f"I: {current:g}mA")
    if _num(c, "wifi") is not None or (c.specs.get("wifi") and c.specs["wifi"].value is True):
        fields.append("wifi")
    if c.price_inr is not None:
        fields.append(f"price: Rs {c.price_inr:g}")
    pins = [f"{p.name}({p.kind})" for p in c.pins]
    if pins:
        shown = pins if max_pins is None or len(pins) <= max_pins else [*pins[:max_pins], f"+{len(pins) - max_pins} more"]
        fields.append("pins: " + ",".join(shown))
    return " | ".join(fields)


def uploaded_parts() -> list[Component]:
    """Uploaded parts (Tier B, unreviewed); [] if the upload service is not available."""
    try:
        from Backend.app.uploads.api import get_datasheet_service

        return get_datasheet_service().uploaded_components()
    except Exception as exc:  # the agent must still work without the upload database
        log.debug("uploaded parts unavailable: %s", exc)
        return []


def agent_catalogue(catalogue: Catalogue | None = None) -> Catalogue:
    """The catalogue the agent may choose from: components.json (+ overlay) plus uploaded parts."""
    catalogue = catalogue or default_catalogue()
    ids = {c.id for c in catalogue.all()}
    extra = [c for c in uploaded_parts() if c.id not in ids]
    return Catalogue([*catalogue.all(), *extra]) if extra else catalogue


def _key(catalogue: Catalogue) -> tuple:
    settings = get_settings()
    path = settings.data_dir / "components.json"
    overlay = overlay_path()
    stamp = (path.stat().st_mtime_ns if path.exists() else 0,
             overlay.stat().st_mtime_ns if overlay and overlay.exists() else 0)
    return stamp, tuple(sorted((c.id, c.tier, c.origin) for c in catalogue.all()))


def build_pack(catalogue: Catalogue) -> str:
    """The pack text for `catalogue` (no caching)."""
    parts = catalogue.all()
    for max_pins in (None, 16, 8, 4):
        lines = [part_line(c, max_pins) for c in parts]
        text = HEADER + "\n" + "\n".join(lines)
        if len(text) <= MAX_CHARS:
            return text
    log.warning("catalogue pack is %d characters (over the ~6k-token budget)", len(text))
    return text


def catalogue_pack(catalogue: Catalogue | None = None) -> str:
    """Cached pack for the agent catalogue; rebuilt when components.json or the uploads change."""
    catalogue = catalogue or agent_catalogue()
    key = _key(catalogue)
    with _lock:
        if _cache["key"] != key:
            _cache["text"], _cache["key"] = build_pack(catalogue), key
        return _cache["text"]  # type: ignore[return-value]
