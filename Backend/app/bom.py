"""
Bill of materials from the selected parts, plus generic extras (breadboard,
jumper wires) added once per project. Prices come only from the catalogue;
any unknown unit price makes the total "partial" rather than a guess.
"""

import csv
import io

from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.schemas import BomLine, SelectedPart

EXTRA_CATEGORIES = ("breadboard", "jumper_set")  # one of each per project, cheapest first


def _merge(lines: list[BomLine]) -> list[BomLine]:
    """Combine lines for the same component (e.g. two 220 Ω resistors)."""
    merged: dict[str, BomLine] = {}
    for line in lines:
        if line.component_id in merged:
            existing = merged[line.component_id]
            merged[line.component_id] = existing.model_copy(update={"quantity": existing.quantity + line.quantity})
        else:
            merged[line.component_id] = line
    return [
        line.model_copy(update={"line_total_inr": None if line.unit_price_inr is None
                                else round(line.unit_price_inr * line.quantity, 2)})
        for line in merged.values()
    ]


def _line(component, quantity: int) -> BomLine:
    return BomLine(component_id=component.id, name=component.name, quantity=quantity,
                   unit_price_inr=component.price_inr, price_source=component.price_source)


def _cheapest(catalogue: Catalogue, category: str):
    candidates = catalogue.by_category(category)
    if not candidates:
        return None
    return min(enumerate(candidates), key=lambda ic: (ic[1].price_inr is None, ic[1].price_inr or 0, ic[0]))[1]


def build_bom(parts: list[SelectedPart], catalogue: Catalogue | None = None) -> tuple[list[BomLine], float | None, bool]:
    """Return (lines, total_inr, partial).

    `total_inr` sums the lines with known prices (None if no price is known);
    `partial` is True when any line has no unit price, so the total is incomplete.
    """
    catalogue = catalogue or default_catalogue()
    lines = [_line(catalogue.get(p.component_id), p.quantity) for p in parts]
    for category in EXTRA_CATEGORIES:
        extra = _cheapest(catalogue, category)
        if extra and extra.id not in {line.component_id for line in lines}:
            lines.append(_line(extra, 1))
    lines = _merge(lines)
    known = [line.line_total_inr for line in lines if line.line_total_inr is not None]
    partial = len(known) < len(lines)
    total = round(sum(known), 2) if known else None
    return lines, total, partial


def export_csv(bom: list[BomLine], total_inr: float | None = None, partial: bool = False) -> str:
    """CSV text with one row per line and a total row ("partial" if any price is unknown)."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["component_id", "name", "quantity", "unit_price_inr", "line_total_inr", "price_source"])
    for line in bom:
        writer.writerow([line.component_id, line.name, line.quantity,
                         "" if line.unit_price_inr is None else f"{line.unit_price_inr:g}",
                         "" if line.line_total_inr is None else f"{line.line_total_inr:g}",
                         line.price_source or ""])
    total_text = "" if total_inr is None else f"{total_inr:g}"
    writer.writerow(["TOTAL", "partial: some prices unknown" if partial else "", "", "", total_text, ""])
    return out.getvalue()
