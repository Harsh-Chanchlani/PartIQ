#!/usr/bin/env python3
"""
One-off merge: data/raw/catalogue_additions.xlsx (+ specs drafted from the local datasheet PDFs)
→ data/raw/component_specs.xlsx, and the human review list Docs/CATALOGUE_REVIEW.md.

    python scripts/merge_catalogue_additions.py            # from Backend/, after backing up the workbook

What it does (column mapping is by header NAME, never by position):
  parts_new      → parts   (appended; component_id must be new; datasheet_file filled from datasheet_map.json)
  parts_updates  → parts   (only capabilities / interface / i2c_address / signal_voltage of existing rows)
  pins_new       → pins    (appended; exact duplicates skipped)
  specs_draft    → specs   (appended; verified = FALSE; extraction_method = "additions_draft")
  DRAFTS below   → specs   (values read from the local PDFs with PyMuPDF; verified = FALSE;
                            extraction_method = "llm_draft"; reviewer_notes = the line read, <= 200 chars)
New optional columns are added to the header when missing: parts (subcategory, family_id, form_factor, tier,
capabilities, interface, i2c_address, signal_voltage, notes) and specs (extraction_method, reviewer_notes).
The converter reads columns by name and ignores unknown ones.

Module vs chip: when the PDF is the datasheet of the IC on a breakout board (which may add a regulator or level
shifting), the value is stored as chip_* (not read by the rule checks) and the module value is listed as missing.
Nothing is ever marked verified; a person reviews Docs/CATALOGUE_REVIEW.md and sets verified = TRUE.
Needs openpyxl (pip install openpyxl). Never edit components.json by hand: run sheet_to_catalogue.py after this.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import openpyxl
import pymupdf

BACKEND = Path(__file__).resolve().parents[1]
RAW = BACKEND / "data" / "raw"
MASTER = RAW / "component_specs.xlsx"
ADDITIONS = RAW / "catalogue_additions.xlsx"
DATASHEETS = BACKEND / "data" / "datasheets"
MAP = BACKEND / "data" / "datasheet_map.json"
REVIEW = BACKEND.parent / "Docs" / "CATALOGUE_REVIEW.md"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sheet_to_catalogue import FIELD_MAP  # noqa: E402

PART_COLUMNS = ("subcategory", "family_id", "form_factor", "tier", "capabilities", "interface",
                "i2c_address", "signal_voltage", "notes")
SPEC_COLUMNS = ("extraction_method", "reviewer_notes")
UPDATE_FIELDS = ("capabilities", "interface", "i2c_address", "signal_voltage")

# ── specs drafted from the local PDFs (PyMuPDF text; page = page number in that PDF file) ──────────────────
# (component_id, field, value, unit, condition, pdf file, page, quote read from the PDF)
SG90 = "sg90_servo__towerpro_sg90_compiled_spec_sheets.pdf"
DHT = "dht22__aosong_am2302_datasheet.pdf"
DS18 = "ds18b20_probe__analog_devices_ds18b20_datasheet.pdf"
TTP = "ttp223_touch__tontek_ttp223-ba6_datasheet.pdf"
SSD = "ssd1306_oled__solomon_systech_ssd1306_datasheet.pdf"
HD = "lcd1602_i2c__hitachi_hd44780u_controller_datasheet.pdf"
PCF = "lcd1602_i2c__ti_pcf8574_io_expander_datasheet.pdf"
BH = "bh1750_module__rohm_bh1750fvi_datasheet.pdf"
BME = "bme280_module__bosch_bme280_product_flyer.pdf"
BMP = "bmp280_module__bosch_bmp280_datasheet.pdf"
VL = "vl53l0x_module__st_vl53l0x_datasheet.pdf"
WS = "ws2812b_strip__worldsemi_ws2812b-v5_datasheet.pdf"
NANO = "arduino_nano__arduino_nano_a000005_user_manual.pdf"
ESP8266 = "nodemcu_esp8266__espressif_esp8266ex_soc_datasheet.pdf"
LM = "lm2596_buck__ti_lm2596_datasheet.pdf"
AMS = "ams1117_3v3__ams_ams1117_regulator_datasheet.pdf"
BSS = "level_shifter_4ch__onsemi_bss138_mosfet_datasheet.pdf"
CFR = "res_330_1k_4k7__yageo_cfr_series_carbon_film_datasheet.pdf"
MUR = "cap_100nf__murata_grm188r71h104ka93_mlcc_datasheet.pdf"
WROOM = "esp32_devkit_v1__esp32-wroom-32_module_datasheet.pdf"

CHIP = "IC datasheet value, NOT the module: the breakout may add a regulator / level shifting. Module range still needed."

DRAFTS = [
    ("sg90_servo", "supply_min", 4.8, "V", "Servo supply. Sources in this compiled PDF disagree: p.3 says 4.0 to 7.2 V, p.1 says 4.8 V (~5V); the conservative TowerPro range is used.", SG90, 4, "OPERATING VOLTAGE: 4.8V~6.0V"),
    ("sg90_servo", "supply_max", 6.0, "V", "Servo supply. Sources in this compiled PDF disagree: p.3 says 4.0 to 7.2 V; the conservative TowerPro range is used.", SG90, 4, "OPERATING VOLTAGE: 4.8V~6.0V"),
    ("dht22", "supply_min", 3.3, "V", "AM2302 module (sensor in its housing); 5.0 V recommended for long cables.", DHT, 4, "The power supply range of AM2302 is 3.3-5.5V,5.0V"),
    ("dht22", "supply_max", 5.5, "V", "AM2302 module; table 2 (p.2) also lists 5.5 V max.", DHT, 4, "The power supply range of AM2302 is 3.3-5.5V,5.0V"),
    ("ds18b20_probe", "supply_min", 3.0, "V", "Local power (not parasite). The probe is the bare DS18B20 in a sleeve, so the chip range applies.", DS18, 2, "Supply Voltage VDD Local power (Note 1) +3.0 +5.5 V"),
    ("ds18b20_probe", "supply_max", 5.5, "V", "Local power (not parasite).", DS18, 2, "Supply Voltage VDD Local power (Note 1) +3.0 +5.5 V"),
    ("ds18b20_probe", "operating_current_ma", 1.5, "mA", "Max active current IDD at VDD = 5 V during temperature conversion / EEPROM write (typ 1 mA).", DS18, 2, "Active Current IDD VDD = 5V (Note 9) 1 1.5 mA"),
    ("ttp223_touch", "supply_min", 2.0, "V", "TTP223 IC operating voltage. Typical modules wire VCC straight to the IC (no regulator); check yours.", TTP, 3, "Operating Voltage VDD 2.0 3 5.5 V"),
    ("ttp223_touch", "supply_max", 5.5, "V", "TTP223 IC operating voltage; typical modules have no regulator.", TTP, 3, "Operating Voltage VDD 2.0 3 5.5 V"),
    ("ttp223_touch", "chip_operating_current_ua", 3.0, "µA", "IC only, low-power mode at VDD = 3 V (typ 1.5 µA); the module's indicator LED adds more. " + CHIP, TTP, 3, "Operating Current IOP VDD=3V - 1.5 3.0 at low power mode uA"),
    ("ssd1306_oled", "chip_logic_supply_min", 1.65, "V", "SSD1306 logic supply VDD. " + CHIP, SSD, 48, "VDD Logic Supply Voltage - 1.65 - 3.3"),
    ("ssd1306_oled", "chip_logic_supply_max", 3.3, "V", "SSD1306 logic supply VDD (absolute max 4 V, p.47). " + CHIP, SSD, 48, "VDD Logic Supply Voltage - 1.65 - 3.3"),
    ("lcd1602_i2c", "chip_supply_min", 2.7, "V", "HD44780U controller (DC characteristics table for 2.7 to 4.5 V); the LCD glass/contrast usually needs ~5 V. " + CHIP, HD, 48, "DC Characteristics (VCC = 2.7 to 4.5 V, Ta = –30 to +75°C*3)"),
    ("lcd1602_i2c", "chip_supply_max", 5.5, "V", "HD44780U controller (table for 4.5 to 5.5 V). " + CHIP, HD, 51, "DC Characteristics (VCC = 4.5 to 5.5 V, Ta = –30 to +75°C*3)"),
    ("lcd1602_i2c", "chip_supply_current_max_ua", 600, "µA", "HD44780U only, Rf oscillation, VCC 4.5-5.5 V (typ 350 µA). Excludes the backlight, which dominates module current.", HD, 51, "Power supply current ICC — 350 600 µA Rf oscillation, 10, 14"),
    ("lcd1602_i2c", "expander_supply_min", 2.5, "V", "PCF8574 I2C backpack chip, recommended operating conditions.", PCF, 4, "VCC Supply voltage 2.5 6 V"),
    ("lcd1602_i2c", "expander_supply_max", 6, "V", "PCF8574 I2C backpack chip, recommended operating conditions.", PCF, 4, "VCC Supply voltage 2.5 6 V"),
    ("bh1750_module", "chip_supply_min", 2.4, "V", "BH1750FVI operating conditions (typ 3.0 V). " + CHIP, BH, 1, "VCC Voltage Vcc 2.4 3.0 3.6 V"),
    ("bh1750_module", "chip_supply_max", 3.6, "V", "BH1750FVI operating conditions (absolute max 4.5 V). " + CHIP, BH, 1, "VCC Voltage Vcc 2.4 3.0 3.6 V"),
    ("bh1750_module", "chip_supply_current_max_ua", 190, "µA", "BH1750FVI measuring, VCC = 3.0 V, Ev = 100 lx (typ 120 µA). " + CHIP, BH, 2, "Supply Current Icc1 － 120 190 µA Ev = 100 lx ※1"),
    ("bme280_module", "chip_supply_min", 1.71, "V", "BME280 VDD from the product flyer (no full datasheet locally). " + CHIP, BME, 1, "Supply voltage VDD 1.71 ... 3.6 V"),
    ("bme280_module", "chip_supply_max", 3.6, "V", "BME280 VDD from the product flyer. " + CHIP, BME, 1, "Supply voltage VDD 1.71 ... 3.6 V"),
    ("bmp280_module", "chip_supply_min", 1.71, "V", "BMP280 sensor supply VDD (typ 1.8 V). " + CHIP, BMP, 7, "Sensor supply voltage VDD ripple max. 50mVpp 1.71 1.8 3.6 V"),
    ("bmp280_module", "chip_supply_max", 3.6, "V", "BMP280 sensor supply VDD. " + CHIP, BMP, 7, "Sensor supply voltage VDD ripple max. 50mVpp 1.71 1.8 3.6 V"),
    ("bmp280_module", "chip_peak_current_max_ua", 1120, "µA", "BMP280 peak current during pressure measurement (typ 720 µA). " + CHIP, BMP, 7, "Peak current Ipeak during pressure 720 1120 µA"),
    ("vl53l0x_module", "chip_supply_min", 2.6, "V", "VL53L0X AVDD recommended operating conditions (typ 2.8 V). " + CHIP, VL, 19, "Voltage (AVDD) 2.6 2.8 3.5"),
    ("vl53l0x_module", "chip_supply_max", 3.5, "V", "VL53L0X AVDD recommended operating conditions. " + CHIP, VL, 19, "Voltage (AVDD) 2.6 2.8 3.5"),
    ("vl53l0x_module", "chip_peak_current_ma", 40, "mA", "VL53L0X peak current including VCSEL (note 3 of the current-consumption table). " + CHIP, VL, 20, "3. Peak current (including VCSEL) can reach 40 mA."),
    ("ws2812b_strip", "supply_min", 3.7, "V", "Per-LED VDD. Printed in the table under the 'Absolute Maximum Ratings' heading: reviewer, confirm it is the operating range.", WS, 2, "Power supply voltage VDD +3.7~+5.3 V"),
    ("ws2812b_strip", "supply_max", 5.3, "V", "Per-LED VDD (same caveat as supply_min).", WS, 2, "Power supply voltage VDD +3.7~+5.3 V"),
    ("ws2812b_strip", "quiescent_current_per_led_ma", 0.6, "mA", "Per LED with all colours off, TA = 25 °C, VDD = 5 V.", WS, 3, "Quiescent Current(center value): 0.6mA"),
    ("ws2812b_strip", "led_test_current_per_color_ma", 12, "mA", "Brightness/wavelength TEST current per colour channel; not a guaranteed maximum. Full white per LED is not stated.", WS, 3, "Brightness IV Green 600 780 1000 mcd 12mA"),
    ("ws2812b_strip", "data_input_high_min_ratio_vdd", 0.63, None, "DIN high threshold as a fraction of VDD (0.63 x 5 V = 3.15 V: 3.3 V data is marginal).", WS, 3, "High Voltage Input VIH 0.63VDD —— VDD+0.7V V DIN，SET"),
    ("arduino_nano", "board_vin_min", 7, "V", "Unregulated external supply on VIN (pin 30).", NANO, 2, "7-15V unregulated external power supply (pin 30)"),
    ("arduino_nano", "board_vin_max", 15, "V", "Unregulated external supply on VIN (pin 30).", NANO, 2, "7-15V unregulated external power supply (pin 30)"),
    ("nodemcu_esp8266", "gpio_max_current_ma", 12, "mA", "ESP8266EX per-I/O maximum (IMAX); applies at the NodeMCU GPIO headers.", ESP8266, 24, "IMAX - - - 12 mA"),
    ("nodemcu_esp8266", "chip_supply_min", 2.5, "V", "ESP8266EX operating voltage. The NodeMCU board has a 3.3 V regulator fed from USB/VIN. " + CHIP, ESP8266, 7, "Operating Voltage 2.5 V ~ 3.6 V"),
    ("nodemcu_esp8266", "chip_supply_max", 3.6, "V", "ESP8266EX operating voltage. " + CHIP, ESP8266, 7, "Operating Voltage 2.5 V ~ 3.6 V"),
    ("nodemcu_esp8266", "chip_operating_current_avg_ma", 80, "mA", "ESP8266EX average operating current (Wi-Fi bursts are higher).", ESP8266, 7, "Operating Current Average value: 80 mA"),
    ("nodemcu_esp8266", "chip_adc_input_max_v", 1.0, "V", "TOUT pin of the chip. NodeMCU boards add a divider so A0 accepts a higher range: check YOUR board.", ESP8266, 22, "The input voltage range is 0 to 1.0 V when TOUT is connected to external"),
    ("lm2596_buck", "chip_vin_min", 4.5, "V", "LM2596 IC recommended supply. Module capacitors may limit the max lower. " + CHIP, LM, 5, "Supply voltage 4.5 40 V"),
    ("lm2596_buck", "chip_vin_max", 40, "V", "LM2596 IC recommended supply; modules often use 35 V input capacitors. " + CHIP, LM, 5, "Supply voltage 4.5 40 V"),
    ("lm2596_buck", "chip_vout_min", 1.2, "V", "Adjustable version output range.", LM, 1, "Adjustable version output voltage range: 1.2-V to 37-V ±4% maximum over line and load conditions"),
    ("lm2596_buck", "chip_vout_max", 37, "V", "Adjustable version output range.", LM, 1, "Adjustable version output voltage range: 1.2-V to 37-V ±4% maximum over line and load conditions"),
    ("lm2596_buck", "chip_max_current_a", 3, "A", "IC rating; cheap modules are usually good for ~2 A without a heatsink (not in this PDF). " + CHIP, LM, 1, "3-A output load current"),
    ("ams1117_3v3", "chip_vin_abs_max_v", 15, "V", "ABSOLUTE MAXIMUM input, not an operating limit.", AMS, 2, "Input Voltage 15V"),
    ("ams1117_3v3", "dropout_max_v", 1.3, "V", "Max dropout at IOUT = 0.8 A (typ 1.1 V); needs VIN >= ~4.6 V for a 3.3 V output at that load.", AMS, 3, "Dropout Voltage ... IOUT = 0.8A (Note 4) 1.1 1.3 V"),
    ("ams1117_3v3", "chip_max_current_a", 1, "A", "IC output current; linear: heat = (VIN - 3.3) x I. " + CHIP, AMS, 1, "Output Current of 1A"),
    ("level_shifter_4ch", "chip_vgs_th_max_v", 1.5, "V", "BSS138 gate threshold (min 0.8, typ 1.3 V): the LV side must sit comfortably above this.", BSS, 2, "VGS(th) Gate Threshold Voltage VDS = VGS, ID = 1 mA 0.8 1.3 1.5 V"),
    ("res_330", "power_rating_w", 0.25, "W", "CFR-25 series designation (from the part number CFR-25 330R).", CFR, 2, "-25 = 1/4W"),
    ("res_1k", "power_rating_w", 0.25, "W", "CFR-25 series designation (from the part number CFR-25 1K).", CFR, 2, "-25 = 1/4W"),
    ("res_4k7", "power_rating_w", 0.25, "W", "CFR-25 series designation (from the part number CFR-25 4K7).", CFR, 2, "-25 = 1/4W"),
    ("cap_100nf", "voltage_rating_v", 50, "V", "Only if the part you buy is this Murata GRM188R71H104KA93 (0603); other 100 nF parts differ.", MUR, 1, "GRM188R71H104KA93_ (0603, X7R:EIA, 0.1uF, DC50V)"),
    ("esp32_devkit_v1", "supply_current_required_min_a", 0.5, "A", "Module requirement on its 3.3 V supply (size the regulator/supply for it); not the DevKit rail capacity.", WROOM, 26, "IV DD Current delivered by external power supply 0.5 - - A"),
]

# specs_todo items that could NOT be drafted from the local PDFs (shown in the review doc)
MISSING = {
    "sg90_servo": "Operating / stall current: not in the local PDF (spec sheets list torque, speed, voltage only).",
    "dht22": "Current: table 2 (p.2) shows 1200 (measuring) / 600 (average) but the unit is not in the PDF text layer; read the table and add with its unit. Data-line output_high_v: not stated (open-drain with pull-up).",
    "ds18b20_probe": None,
    "ttp223_touch": "Module current (IC + indicator LED): not in the IC datasheet.",
    "ssd1306_oled": "Module supply range and current (module adds a regulator + charge pump); on-board regulator / pull-up voltage: needs the module schematic.",
    "lcd1602_i2c": "Module current including backlight, and the backpack pull-up voltage: needs the backpack schematic / seller page.",
    "bh1750_module": "GY-302 module supply range (has a regulator on most boards): needs the module page.",
    "bme280_module": "Module supply range and current; only a 2-page product flyer is local (no full datasheet).",
    "bmp280_module": "Module supply range (3.3 V-only vs regulated boards differ).",
    "vl53l0x_module": "Module supply range (most breakouts regulate to 2.8 V and level-shift I2C) and average ranging current (the table row is cut in the text layer).",
    "ws2812b_strip": "Current per LED at full white is not stated (only 12 mA per colour as a test condition).",
    "ldr_module": "No local PDF.",
    "dfplayer_mini": "No local PDF.",
    "soil_cap_v12": "Supply range and current: the local PDF is only the SEN0193 schematic.",
    "hc_sr04": "No local PDF.",
    "float_switch": "No local PDF.",
    "pump_mini_5v": "No local PDF (rated voltage, current, inductive).",
    "buzzer_active_5v": "No local PDF.",
    "led_5mm_red": "No local PDF.",
    "relay_1ch_5v": "Module supply range: the Songle relay PDF gives the coil only (5 V nominal, pickup <= 75 %); load current is already covered by the existing coil-current row (71.4 mA).",
    "arduino_nano": "gpio_max_current_ma: the manual's power table says 'TBC'.",
    "nodemcu_esp8266": "Board VIN range and the A0 input range of the board (divider): not in the SoC datasheet.",
    "lm2596_buck": "Module ratings (input capacitor voltage, continuous current without heatsink).",
    "ams1117_3v3": "Recommended operating input max (only the 15 V absolute maximum is given).",
    "level_shifter_4ch": "LV/HV ranges and max frequency of the board: needs the board maker's guide.",
    "res_330 / res_1k / res_4k7": "Tolerance: the series offers ±2 % and ±5 % (suffix letter); the part numbers do not say which.",
    "cap_100nf / cap_100uf": "100 µF voltage rating: the RS Pro series lists 16-63 V variants of 100 µF; the bought one is unknown.",
    "esp32_devkit_v1": "3V3 rail capacity and board VIN of the DevKit carrier: not in the module datasheet.",
    "arduino_uno_r3": "5V / 3V3 rail max current: the manual prints 'xx mA'.",
    "psu_5v_2a": "No local PDF (adapter label / seller page).",
    "batt_4aa": "No local PDF (cell chemistry decides 6 V alkaline vs 4.8 V NiMH).",
}


def _rows(ws) -> tuple[list[str], list[dict]]:
    values = list(ws.iter_rows(values_only=True))
    header = [str(h).strip() if h is not None else "" for h in values[0]]
    rows = [dict(zip(header, r)) for r in values[1:] if any(v not in (None, "") for v in r)]
    return header, rows


def _ensure_columns(ws, names) -> dict[str, int]:
    header = [c.value for c in ws[1]]
    for name in names:
        if name not in header:
            header.append(name)
            ws.cell(row=1, column=len(header), value=name)
    return {h: i + 1 for i, h in enumerate(header) if h}


def _append(ws, cols: dict[str, int], record: dict) -> None:
    row = ws.max_row + 1
    while row > 2 and all(ws.cell(row=row - 1, column=c).value in (None, "") for c in cols.values()):
        row -= 1  # reuse trailing blank rows
    for key, value in record.items():
        if key in cols and value not in (None, ""):
            ws.cell(row=row, column=cols[key], value=value)


def _check_quotes() -> list[str]:
    """Every DRAFTS quote must be findable on its page (whitespace-insensitive, tolerant of table layout)."""
    problems = []
    for cid, field, _v, _u, _c, pdf, page, quote in DRAFTS:
        path = DATASHEETS / pdf
        if not path.is_file():
            problems.append(f"{cid}.{field}: {pdf} missing")
            continue
        with pymupdf.open(path) as doc:
            words = " ".join(w[4] for w in doc[page - 1].get_text("words")).replace("　", " ")
        tokens = [t for t in quote.replace("...", " ").split() if len(t) > 1][:6]
        if not all(t in words for t in tokens):
            problems.append(f"{cid}.{field}: quote not found on {pdf} p.{page}")
    return problems


def merge() -> dict:
    datasheet_map = json.loads(MAP.read_text(encoding="utf-8"))
    master, additions = openpyxl.load_workbook(MASTER), openpyxl.load_workbook(ADDITIONS)
    report: dict = {"parts_added": [], "parts_skipped": [], "parts_updated": [], "pins_added": 0, "pins_skipped": 0,
                    "specs_draft_added": 0, "pdf_drafts_added": [], "spec_collisions": [], "mapping": {}}

    # parts
    parts = master["parts"]
    pcols = _ensure_columns(parts, PART_COLUMNS)
    _, existing_parts = _rows(parts)
    ids = {r["component_id"] for r in existing_parts}
    _, new_parts = _rows(additions["parts_new"])
    report["mapping"]["parts_new"] = {k: (k if k in pcols else "(dropped: no such column)") for k in new_parts[0]}
    for r in new_parts:
        cid = r["component_id"]
        if cid in ids:
            report["parts_skipped"].append(cid)
            continue
        files = datasheet_map.get(cid)
        record = {**r, "datasheet_file": files[0] if files else None}
        _append(parts, pcols, record)
        ids.add(cid)
        report["parts_added"].append(cid)
    _, updates = _rows(additions["parts_updates"])
    by_row = {parts.cell(row=n, column=pcols["component_id"]).value: n for n in range(2, parts.max_row + 1)}
    for u in updates:
        n = by_row.get(u["component_id"])
        if n is None:
            report["parts_skipped"].append(f"update:{u['component_id']}")
            continue
        changed = []
        for field in UPDATE_FIELDS:
            if u.get(field) not in (None, ""):
                parts.cell(row=n, column=pcols[field], value=u[field])
                changed.append(field)
        report["parts_updated"].append((u["component_id"], changed))

    # pins
    pins = master["pins"]
    pin_cols = {c.value: i + 1 for i, c in enumerate(pins[1]) if c.value}
    _, old_pins = _rows(pins)
    seen = {tuple(str(p.get(k) or "") for k in ("component_id", "pin_name", "kind_code", "voltage", "kind")) for p in old_pins}
    _, new_pins = _rows(additions["pins_new"])
    report["mapping"]["pins_new"] = {k: k for k in new_pins[0]}
    for p in new_pins:
        key = tuple(str(p.get(k) or "") for k in ("component_id", "pin_name", "kind_code", "voltage", "kind"))
        if key in seen:
            report["pins_skipped"] += 1
            continue
        seen.add(key)
        _append(pins, pin_cols, p)
        report["pins_added"] += 1

    # specs
    specs = master["specs"]
    scols = _ensure_columns(specs, SPEC_COLUMNS)
    _, old_specs = _rows(specs)
    defined = {(s["component_id"], FIELD_MAP.get(s["field"], s["field"])) for s in old_specs if s.get("value") not in (None, "")}
    _, drafts = _rows(additions["specs_draft"])
    for s in drafts:
        key = (s["component_id"], FIELD_MAP.get(s["field"], s["field"]))
        if key in defined:
            report["spec_collisions"].append(f"specs_draft {key}")
            continue
        defined.add(key)
        _append(specs, scols, {**s, "verified": False, "extraction_method": "additions_draft"})
        report["specs_draft_added"] += 1
    for cid, field, value, unit, condition, pdf, page, quote in DRAFTS:
        key = (cid, FIELD_MAP.get(field, field))
        if key in defined:
            report["spec_collisions"].append(f"pdf draft {key}")
            continue
        defined.add(key)
        _append(specs, scols, {"component_id": cid, "field": field, "value": value, "unit": unit,
                               "condition": condition, "source_file": pdf, "page": page, "verified": False,
                               "extraction_method": "llm_draft", "reviewer_notes": quote[:200]})
        report["pdf_drafts_added"].append(f"{cid}.{field}")

    master.save(MASTER)
    return report


def write_review(report: dict) -> None:
    additions = openpyxl.load_workbook(ADDITIONS)
    _, downloads = _rows(additions["downloads"])
    _, new_parts = _rows(additions["parts_new"])
    drafted = {}
    for d in DRAFTS:
        drafted.setdefault(d[0], []).append(d[1])
    rule_visible = {"supply_min", "supply_max", "operating_current_ma", "rated_current_ma", "gpio_max_current_ma"}

    lines = [
        "# Catalogue review: drafted specs",
        "",
        f"Generated {date.today():%Y-%m-%d} by `Backend/scripts/merge_catalogue_additions.py` on branch "
        "`data/catalogue-expansion`. Every row below is in `Backend/data/raw/component_specs.xlsx` with "
        "`verified = FALSE` and `extraction_method = llm_draft`. Values were read from the LOCAL PDFs in "
        "`Backend/data/datasheets/` with PyMuPDF (no web). Page = page number inside that PDF file.",
        "",
        "**How to review:** open the PDF at the page, check value, unit and condition against the quote, then set "
        "`verified` to TRUE in the workbook (or fix the row) and re-run `python scripts/sheet_to_catalogue.py` "
        "from `Backend/`. `chip_*` fields are deliberately not read by the rule checks: they describe the IC, "
        "not the breakout board.",
        "",
        "| ✓ | Part | Field | Value | Unit | PDF | Page | Quote (as read) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for cid, field, value, unit, _cond, pdf, page, quote in DRAFTS:
        q = quote.replace("|", "/")
        lines.append(f"| ☐ | `{cid}` | `{field}` | {value} | {unit or ''} | {pdf} | {page} | “{q}” |")
    lines += ["", f"{len(DRAFTS)} drafted values. Conditions (module vs chip, test conditions, caveats) are in the "
              "workbook's `condition` column.", ""]

    lines += ["## Parts that can be promoted to Tier A once reviewed", "",
              "Tier A = auto-selectable with complete data. A part qualifies when its pins and `required_pins` are "
              "in the workbook and the values the rule checks read (supply range, load current where relevant) are "
              "drafted from its datasheet. Promote by setting `tier` to A after verifying the rows above.", "",
              "| Part | Why it qualifies | Still check |", "|---|---|---|"]
    promote = [
        ("ds18b20_probe", "supply 3.0-5.5 V and active current 1.5 mA from the datasheet; pins + required_pins", "pull-up value (4.7 k) on DQ"),
        ("dht22", "supply 3.3-5.5 V from the datasheet; pins + required_pins", "add the current with its unit (p.2 table) first"),
        ("ttp223_touch", "supply 2.0-5.5 V (IC wired straight to VCC on typical modules); pins + required_pins", "confirm your module has no regulator; module current"),
        ("ws2812b_strip", "supply 3.7-5.3 V, data threshold 0.63 x VDD; pins + required_pins", "heading of the VDD table (operating vs absolute max); strip current budget"),
        ("sg90_servo", "supply 4.8-6.0 V; pins + required_pins", "add the stall current (seller sheet) before power-budget checks rely on it"),
        ("res_330 / res_1k / res_4k7", "passive, 1/4 W rating from the series datasheet; pins + required_pins", "tolerance of the bought parts"),
        ("cap_100nf", "passive, 50 V rating (if it is the Murata part); pins + required_pins", "that the bought part is GRM188R71H104KA93"),
        ("push_button_6mm", "passive input; pins + required_pins", "nothing rule-critical"),
    ]
    lines += [f"| `{p}` | {why} | {check} |" for p, why, check in promote]
    lines += ["", "Not yet: the I2C breakouts (`ssd1306_oled`, `lcd1602_i2c`, `bh1750_module`, `bme280_module`, "
              "`bmp280_module`, `vl53l0x_module`) need the MODULE supply range; the boards (`arduino_nano`, "
              "`nodemcu_esp8266`) need GPIO current / board limits; power modules (`lm2596_buck`, `ams1117_3v3`) "
              "need module ratings; the 9 suggested parts have no datasheet yet.", ""]

    lines += ["## Values NOT in the local PDFs (left out, not guessed)", "", "| Part | What is missing |", "|---|---|"]
    lines += [f"| `{cid}` | {why} |" for cid, why in MISSING.items() if why]
    lines += [""]

    lines += ["## Datasheets still to obtain (nothing was downloaded)", "",
              "From the `downloads` tab of `catalogue_additions.xlsx`. Save each PDF into `Backend/data/datasheets/` "
              "as `<component_id>__<maker>_<part>_datasheet.pdf`, add it to `datasheet_map.json`, then run "
              "`python scripts/ingest_datasheets.py`.", "", "| Part | Component id | Best source |", "|---|---|---|"]
    lines += [f"| {d['part']} | `{d['component_id']}` | {d['best source']} |" for d in downloads]
    lines += ["", "## Merge report", "",
              f"- parts added: {len(report['parts_added'])} ({', '.join(report['parts_added'])})",
              f"- parts updated (capabilities / interface / i2c_address / signal_voltage only): {len(report['parts_updated'])}",
              f"- pins added: {report['pins_added']} (exact duplicates skipped: {report['pins_skipped']})",
              f"- specs_draft rows added: {report['specs_draft_added']}; PDF drafts added: {len(report['pdf_drafts_added'])}",
              f"- skipped (already defined): {', '.join(report['spec_collisions']) or 'none'}",
              f"- new parts without a local datasheet: "
              + ", ".join(f"`{p['component_id']}`" for p in new_parts if p['component_id'] not in json.loads(MAP.read_text())),
              ""]
    REVIEW.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    problems = _check_quotes()
    if problems:
        print("quote check failed:", *problems, sep="\n  ")
        return 1
    report = merge()
    write_review(report)
    print(json.dumps({k: (len(v) if isinstance(v, list) and k != "spec_collisions" else v)
                      for k, v in report.items() if k != "mapping"}, indent=1, default=str))
    print("column mapping:", json.dumps(report["mapping"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
