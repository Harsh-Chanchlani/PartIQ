#!/usr/bin/env python3
"""Check the component data package before re-ingesting.

Usage (from Backend/):  python scripts/validate_package.py
   or point it elsewhere: python validate_package.py --data-dir Backend/data

Checks:
  1. every datasheet_file in the parts tab and every file in datasheet_map.json exists
  2. every PDF in the datasheets folder is referenced, has a text layer, and is not encrypted
  3. every specs row: component exists, page is a single number within the PDF's page count
  4. every source_quote still appears on its cited page (catches pages shifted by a PDF swap)
  5. no duplicate (component_id, field) specs rows, no duplicate pins, valid kind_code values
  6. capabilities used in parts are listed in capabilities.yaml
Exits with status 1 if anything is wrong. Read-only: changes nothing.
"""
import argparse
import json
import re
import sys
from pathlib import Path

try:
    import openpyxl
    import pymupdf
except ImportError:
    sys.exit("pip install openpyxl pymupdf")

KIND_CODES = {"power_in", "power_out", "gnd", "analog_out", "digital_out", "digital_in", "gpio", "adc", "pwm", "terminal", "reserved"}
norm = lambda s: re.sub(r"\s+", " ", str(s)).strip()


def rows(ws):
    hdr = [c.value for c in ws[1]]
    return [dict(zip(hdr, r)) for r in ws.iter_rows(min_row=2, values_only=True) if any(v is not None for v in r)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(Path(__file__).resolve().parents[1] / "data"))
    a = ap.parse_args()
    data = Path(a.data_dir)
    wb_path, ds_dir = data / "raw" / "component_specs.xlsx", data / "datasheets"
    if not wb_path.exists():  # allow running inside the unzipped package
        wb_path, ds_dir, data = Path("component_specs.xlsx"), Path("datasheets"), Path(".")
    errors, warnings = [], []
    wb = openpyxl.load_workbook(wb_path)
    parts = {r["component_id"]: r for r in rows(wb["parts"])}
    specs, pins = rows(wb["specs"]), rows(wb["pins"])
    dmap = json.loads((data / "datasheet_map.json").read_text())

    pdfs, pages, text = {}, {}, {}
    for f in sorted(ds_dir.glob("*.pdf")):
        d = pymupdf.open(f)
        pdfs[f.name] = d
        pages[f.name] = d.page_count
        if d.is_encrypted:
            errors.append(f"{f.name}: encrypted")
        avg = sum(len(p.get_text()) for p in d) / max(d.page_count, 1)
        if avg < 200:
            errors.append(f"{f.name}: almost no text ({avg:.0f} chars/page) - scanned or broken text layer")

    referenced = set()
    for cid, p in parts.items():
        f = p.get("datasheet_file")
        if f:
            referenced.add(f)
            if f not in pdfs:
                errors.append(f"parts/{cid}: datasheet_file '{f}' not found in {ds_dir}")
    for cid, files in dmap.items():
        if cid not in parts:
            errors.append(f"datasheet_map: '{cid}' is not a component_id in the parts tab")
        for f in files:
            referenced.add(f)
            if f not in pdfs:
                errors.append(f"datasheet_map/{cid}: '{f}' not found")
    for f in pdfs:
        if f not in referenced:
            warnings.append(f"{f}: PDF not referenced by any component (it would be ingested without a component_id)")

    seen = set()
    for s in specs:
        cid, field = s["component_id"], s["field"]
        if cid not in parts:
            errors.append(f"specs: unknown component_id '{cid}'")
        key = (cid, field)
        if key in seen:
            errors.append(f"specs: duplicate row {key}")
        seen.add(key)
        f, page = s.get("source_file"), s.get("page")
        if f in pdfs:
            if not isinstance(page, int):
                errors.append(f"specs {key}: page must be one whole number, got {page!r}")
                continue
            if not 1 <= page <= pages[f]:
                errors.append(f"specs {key}: page {page} outside 1..{pages[f]} of {f}")
                continue
            q = s.get("source_quote")
            if q and norm(q) not in norm(pdfs[f][page - 1].get_text()):
                errors.append(f"specs {key}: source_quote not found on {f} p.{page}")
        elif f and str(f).endswith(".pdf") and not str(f).startswith("http"):
            warnings.append(f"specs {key}: source_file '{f}' is not in the datasheets folder")
        if s.get("verified") is not True:
            pass  # counted below

    pseen = set()
    for p in pins:
        k = (p["component_id"], str(p["pin_name"]))
        if p["component_id"] not in parts:
            errors.append(f"pins: unknown component_id '{p['component_id']}'")
        if k in pseen:
            errors.append(f"pins: duplicate {k}")
        pseen.add(k)
        if p.get("kind_code") not in KIND_CODES:
            errors.append(f"pins {k}: invalid kind_code {p.get('kind_code')!r}")

    cap_file = data / "capabilities.yaml"
    if cap_file.exists():
        known = set(re.findall(r"id:\s*([\w.]+)", cap_file.read_text()))
        for cid, p in parts.items():
            for c in str(p.get("capabilities") or "").split(","):
                if c.strip() and c.strip() not in known:
                    errors.append(f"parts/{cid}: capability '{c.strip()}' missing from capabilities.yaml")

    unverified = sum(1 for s in specs if s.get("verified") is not True)
    print(f"parts={len(parts)} specs={len(specs)} (unverified={unverified}) pins={len(pins)} pdfs={len(pdfs)}")
    for w in warnings:
        print("WARN ", w)
    for e in errors:
        print("ERROR", e)
    print("OK" if not errors else f"{len(errors)} error(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
