# ProtoPilot component data package

Clean rebuild of the component data, ready for manual verification and a fresh ingestion.

## What's inside

| File | Put it at | What it is |
|---|---|---|
| `datasheets/` (25 PDFs) | `Backend/data/datasheets/` (replace the folder contents) | Your checked PDFs, renamed to `<component_id>__<manufacturer>__<part_number>__datasheet.pdf` |
| `component_specs.xlsx` | `Backend/data/raw/component_specs.xlsx` | Master workbook: parts, specs (with PDF page + exact quote), pins, review, missing_data |
| `datasheet_map.json` | `Backend/data/datasheet_map.json` | component_id -> **list** of PDFs (shared and multi-PDF parts) |
| `capabilities.yaml` | `Backend/data/capabilities.yaml` | All capability ids used in the parts tab, with labels |
| `validate_package.py` | `Backend/scripts/validate_package.py` | Read-only checker: files, pages, quotes, duplicates, kind codes |
| `rename_log.json` | keep for reference | Old filename -> new filename |

## Changes made to the PDFs

- All 25 files renamed to the convention. `bst-bme280-ds002.pdf` became `bme280_module__bosch__bme280__datasheet.pdf`.
- **IRLZ44N:** the original PDF had a broken text layer (gibberish), so nothing could be searched or cited. It was replaced with an **OCR'd copy** (same pages, searchable text). The OCR has small errors, so verify its values against the page image.
- **One shared resistor PDF** (`resistors__yageo__cfr-series__datasheet.pdf`) is mapped to res_220, res_330, res_1k, res_4k7, res_10k and res_1k_2k.
- **LCD1602 I2C** has two PDFs (PCF8574 backpack + HD44780 controller).
- **Not in your zip** (their earlier PDFs): `soil_cap_v12`, `pir_hc_sr501`, `relay_1ch_5v`. Their spec rows were carried over and flagged; add the PDFs back if you still want them cited.

## The workbook

- **specs:** 177 rows.
  - **91 rows were extracted from these PDFs** with the exact sentence in `source_quote`, and a script confirmed every quote appears on the cited page.
  - The rest are carried-over rows, project rules (`required_pins`, forbidden pins) and board-pinout drafts.
  - **Every row is `verified = FALSE`.** Page numbers are **PDF page numbers**.
- **parts:** 52 components (the original 20 + 32 new). The original 20 stay **tier A** so the templates keep working; new parts are **tier B** until verified.
- **pins:** 257 rows. DHT22 pins now follow the datasheet's wired version (VDD, DATA, GND).
- **review:** 16 specific things to check (SMD 100 nF cap, chip-vs-module supply limits, the OCR'd IRLZ44N, the LCD address, SG90 conflicting voltages…).
- **missing_data:** parts that still lack supply/current data or a PDF.

## How to verify (manual)

1. Open `component_specs.xlsx` > `specs`, filter by `component_id`.
2. For each row, open the PDF at `page`, find `source_quote`, and check `value`/`unit`/`condition`.
3. Set `verified` to TRUE (drop-down) or fix the value, and put your initials in `reviewer_notes`.
4. When all the rule-critical rows of a new part are verified, change its `tier` to A in `parts`.

## Then re-ingest from scratch

1. Copy the files to the locations above (back up the old ones first).
2. `python scripts/validate_package.py` must end with `OK` (warnings about the 3 missing PDFs are expected until you add them).
3. `python scripts/sheet_to_catalogue.py` → `components.json`.
4. Clear the Qdrant collection and run `python scripts/ingest_datasheets.py` (see the clean re-ingest steps).

**Repo changes this package needs** (give the prompt below to Claude Code once, before step 3):

```text
TASK — ADOPT THE NEW COMPONENT DATA PACKAGE (branch: create `data/package-v2` from main)
Files are already in place: Backend/data/datasheets/ (renamed PDFs), Backend/data/raw/component_specs.xlsx, Backend/data/datasheet_map.json (component -> LIST of files), Backend/data/capabilities.yaml, Backend/scripts/validate_package.py.
1. Run validate_package.py and report.
2. Converter (sheet_to_catalogue.py): accept the new columns without breaking older workbooks — parts: subcategory, family_id, form_factor, tier, capabilities, interface, i2c_address, signal_voltage, datasheet_url, notes; specs: source_quote, extraction_method, reviewer_notes (carry them into each Spec). Add the new type slugs (servo, temp_humidity_sensor, temperature_sensor, touch_sensor, button, display, buck_converter, regulator, light_sensor, env_sensor, pressure_sensor, led_strip, level_shifter, capacitor, fan, transistor, reed_switch, charger, battery_holder, solar_panel, audio_module, speaker) and interface value uart_module to the allowed lists. Field names in the specs tab are already the rule names (supply_min, vgs_th_max, i2c_address, ...); keep FIELD_MAP for old workbooks only.
3. Rules: also read chip_supply_min/max, logic_supply_min/max, io_voltage_abs_max, gpio_source_current_typical_ma (treat as WARN above 20 mA when no gpio_max_current_ma exists), current_max_ma/current_ma, vin_min/max. Missing value -> UNKNOWN (unchanged behaviour).
4. Ingestion: datasheet_map values are lists; one PDF may map to several components. Store payload component_ids: [..] (list) plus component_id for the first one; ingest each file ONCE (dedupe by file hash) and filter retrieval with "component_ids contains X". Skip and report PDFs with < 200 chars/page.
5. Run sheet_to_catalogue.py, pytest -q, and update tests that assume 20 parts. Do NOT re-ingest yet (I will after manual verification). Do not set verified = TRUE anywhere.
```
