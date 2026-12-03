#!/usr/bin/env python3
"""
Convert Backend/data/raw/component_specs.xlsx into Backend/data/components.json.

The workbook is the editable source of truth (tabs: specs, parts, pins).
Output matches the app's catalogue format:
  - every spec keeps its provenance (unit, condition, source file, page, verified)
  - `category` is a machine slug from the parts.type column (used by the selector)
  - pin `kind` is a code from pins.kind_code (used by pin assignment and rules)
Raw field names stay unchanged in the workbook; FIELD_MAP renames them for the rules
and the original name is kept in `source_field`.

Dependency-free (standard library only). Run from Backend/:
    python scripts/sheet_to_catalogue.py
Exits with status 1 and a list of problems if any row is invalid.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"m": MAIN_NS, "r": REL_NS}

FIELD_MAP = {
    "digital_logic_reference_voltage": "logic_voltage",
    "operating_voltage_min": "module_supply_min",
    "operating_voltage_max": "module_supply_max",
    "supply_voltage_min": "supply_min",
    "supply_voltage_max": "supply_max",
    "output_voltage_high": "output_high_v",
    "gate_threshold_voltage_max": "vgs_th_max",
    "drain_source_breakdown_voltage": "vds_max",
    "drain_source_voltage_max": "vds_max",
    "continuous_drain_current_tc25c": "id_max_a",
    "logic_level_gate_drive": "logic_level",
    "peak_repetitive_reverse_voltage": "vrrm_v",
    "average_rectified_forward_current": "if_a",
    "rated_coil_voltage": "coil_voltage",
    "coil_current_5v_l_type": "coil_current_ma",
}

LIST_FIELDS = {"forbidden_pins", "strapping_pins", "input_only_pins", "adc1_pins", "adc2_pins", "adc_pins"}
BOOL_FIELDS = {"logic_level", "wifi", "inductive", "has_flyback"}
UNIT_ALIASES = {"VDC": "V", "Vdc": "V", "KB": "kB"}

CATEGORIES = {
    "microcontroller", "soil_sensor", "distance_sensor", "level_switch", "motion_sensor",
    "pump", "buzzer", "led", "resistor", "mosfet", "mosfet_module", "relay_module",
    "diode", "power_supply", "battery", "breadboard", "jumper_set",
}
PIN_KINDS = {
    "power_in", "power_out", "gnd", "analog_out", "digital_out", "digital_in",
    "gpio", "adc", "pwm", "terminal", "reserved",
}


# ---------- xlsx reading (standard library) ----------

def col_index(cell_ref: str) -> int:
    letters = re.match(r"[A-Z]+", cell_ref).group(0)
    result = 0
    for char in letters:
        result = result * 26 + ord(char) - 64
    return result - 1


def parse_number_or_text(value):
    if value is None:
        return None
    if isinstance(value, (int, float, bool)):
        return value
    text = str(value).strip()
    if text == "":
        return None
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", text):
        return float(text)
    return text


def read_xlsx_sheets(path: Path) -> dict[str, list[dict]]:
    with zipfile.ZipFile(path, "r") as zf:
        workbook_root = ET.fromstring(zf.read("xl/workbook.xml"))
        rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_targets = {}
        for rel in rels_root.findall(f"{{{PKG_REL_NS}}}Relationship"):
            target = rel.attrib["Target"]
            target = target.lstrip("/") if target.startswith("/") else (target if target.startswith("xl/") else "xl/" + target)
            rel_targets[rel.attrib["Id"]] = target

        shared = []
        if "xl/sharedStrings.xml" in zf.namelist():
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for item in ss_root.findall("m:si", NS):
                shared.append("".join(t.text or "" for t in item.findall(".//m:t", NS)))

        sheets = {}
        for sheet_el in workbook_root.findall("m:sheets/m:sheet", NS):
            name = sheet_el.attrib["name"]
            target = rel_targets[sheet_el.attrib[f"{{{REL_NS}}}id"]]
            sheet_root = ET.fromstring(zf.read(target))
            rows = []
            for row_el in sheet_root.findall(".//m:sheetData/m:row", NS):
                cells = {}
                for cell in row_el.findall("m:c", NS):
                    idx = col_index(cell.attrib.get("r", "A1"))
                    ctype = cell.attrib.get("t")
                    v_el = cell.find("m:v", NS)
                    value = v_el.text if v_el is not None else None
                    if ctype == "s" and value is not None:
                        value = shared[int(value)]
                    elif ctype == "inlineStr":
                        value = "".join(t.text or "" for t in cell.findall(".//m:t", NS))
                    elif ctype == "b":
                        value = value == "1"
                    elif ctype != "str":
                        value = parse_number_or_text(value)
                    cells[idx] = value
                if cells:
                    rows.append([cells.get(i) for i in range(max(cells) + 1)])
            if not rows:
                sheets[name] = []
                continue
            headers = [str(v).strip() if v is not None else "" for v in rows[0]]
            records = []
            for values in rows[1:]:
                values += [None] * (len(headers) - len(values))
                record = {headers[i]: values[i] for i in range(len(headers)) if headers[i]}
                if any(v not in (None, "") for v in record.values()):
                    records.append(record)
            sheets[name] = records
        return sheets


# ---------- value conversion ----------

def to_bool(value):
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"yes", "true", "1"}:
        return True
    if text in {"no", "false", "0"}:
        return False
    raise ValueError(f"not a yes/no value: {value!r}")


def convert_value(field: str, value):
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    if field in LIST_FIELDS:
        return value if isinstance(value, list) else [p.strip() for p in str(value).split(",") if p.strip()]
    if field in BOOL_FIELDS:
        return to_bool(value)
    return parse_number_or_text(value)


def parse_page(page):
    """Return (first page as int or None, original page text or None). '9-10' -> (9, '9-10')."""
    if page is None or str(page).strip() == "":
        return None, None
    text = str(page).strip()
    if isinstance(page, float) and page.is_integer():
        text = str(int(page))
    m = re.match(r"\d+", text)
    return (int(m.group(0)) if m else None), text


def parse_voltage(value):
    """'5 V' -> 5.0, '3.3 V when HIGH' -> 3.3, '5–20 VDC' -> None (a range stays in description)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value)
    if re.search(r"\d\s*[–-]\s*\d", text):
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(m.group(0)) if m else None


def to_bool_cell(value, default=False):
    if value is None or value == "":
        return default
    return to_bool(value)


# ---------- build ----------

def build_catalogue(sheets) -> tuple[dict, list[str]]:
    errors: list[str] = []
    missing = {"specs", "parts", "pins"} - set(sheets)
    if missing:
        return {}, [f"workbook is missing tabs: {sorted(missing)}"]

    parts = sheets["parts"]
    ids = [str(r.get("component_id")).strip() for r in parts if r.get("component_id")]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        errors.append(f"duplicate component_id in parts: {sorted(dupes)}")
    known = set(ids)

    specs_by_id: dict[str, dict] = {cid: {} for cid in ids}
    for n, row in enumerate(sheets["specs"], start=2):
        cid = str(row.get("component_id") or "").strip()
        field = str(row.get("field") or "").strip()
        if not cid or not field:
            continue
        if cid not in known:
            errors.append(f"specs row {n}: unknown component_id {cid!r}")
            continue
        rule_field = FIELD_MAP.get(field, field)
        try:
            value = convert_value(rule_field, row.get("value"))
        except ValueError as exc:
            errors.append(f"specs row {n} ({cid}.{field}): {exc}")
            continue
        if value is None:
            continue  # unknown stays absent -> rules report UNKNOWN
        page, page_ref = parse_page(row.get("page"))
        unit = row.get("unit")
        unit = UNIT_ALIASES.get(unit, unit) if isinstance(unit, str) else unit
        if rule_field in specs_by_id[cid]:
            errors.append(f"specs row {n}: {cid}.{rule_field} defined twice (check FIELD_MAP collisions)")
            continue
        specs_by_id[cid][rule_field] = {
            "value": value,
            "unit": unit or None,
            "condition": row.get("condition") or None,
            "source_file": row.get("source_file") or None,
            "source_page": page,
            "page_ref": page_ref,
            "verified": to_bool_cell(row.get("verified")),
            "source_field": field,
        }

    pins_by_id: dict[str, list] = {cid: [] for cid in ids}
    for n, row in enumerate(sheets["pins"], start=2):
        cid = str(row.get("component_id") or "").strip()
        name = row.get("pin_name")
        if not cid or not name:
            continue
        if cid not in known:
            errors.append(f"pins row {n}: unknown component_id {cid!r}")
            continue
        kind = str(row.get("kind_code") or "").strip()
        if kind not in PIN_KINDS:
            errors.append(f"pins row {n} ({cid}.{name}): kind_code {kind!r} not in {sorted(PIN_KINDS)}")
            continue
        pins_by_id[cid].append({
            "name": str(name).strip(),
            "kind": kind,
            "voltage": parse_voltage(row.get("voltage")),
            "description": row.get("kind") or None,
            "voltage_note": str(row.get("voltage")) if row.get("voltage") not in (None, "") else None,
        })

    components = []
    for n, row in enumerate(parts, start=2):
        cid = str(row.get("component_id") or "").strip()
        if not cid:
            continue
        ctype = str(row.get("type") or "").strip()
        if ctype not in CATEGORIES:
            errors.append(f"parts row {n} ({cid}): type {ctype!r} not in {sorted(CATEGORIES)}")
        price = parse_number_or_text(row.get("price_inr"))
        if price is not None and not isinstance(price, (int, float)):
            errors.append(f"parts row {n} ({cid}): price_inr {price!r} is not a number")
            price = None
        components.append({
            "id": cid,
            "name": row.get("name") or cid,
            "category": ctype,
            "category_label": row.get("category") or None,
            "manufacturer": row.get("manufacturer") or None,
            "part_number": row.get("part_number") or None,
            "price_inr": price,
            "price_source": row.get("price_source") or None,
            "datasheet_file": row.get("datasheet_file") or None,
            "wokwi_part": row.get("wokwi_part") or None,
            "pins": pins_by_id.get(cid, []),
            "specs": specs_by_id.get(cid, {}),
        })

    return {"schema_version": 3, "generated_from": "data/raw/component_specs.xlsx", "components": components}, errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert component workbook to catalogue JSON.")
    parser.add_argument("--input", default="data/raw/component_specs.xlsx")
    parser.add_argument("--output", default="data/components.json")
    args = parser.parse_args()
    backend_dir = Path(__file__).resolve().parents[1]
    input_path = (backend_dir / args.input).resolve()
    output_path = (backend_dir / args.output).resolve()
    if not input_path.exists():
        print(f"input not found: {input_path}", file=sys.stderr)
        return 1

    catalogue, errors = build_catalogue(read_xlsx_sheets(input_path))
    if errors:
        print(f"{len(errors)} problem(s); components.json NOT written:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(catalogue, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    comps = catalogue["components"]
    no_pins = [c["id"] for c in comps if not c["pins"]]
    print(f"Wrote {len(comps)} components to {output_path}")
    if no_pins:
        print(f"Note: no pins yet for: {', '.join(no_pins)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
