# Component specification extraction notes

## Folder contract

- `data/datasheets/`: the supplied, component-named PDF references.
- `data/raw/component_specs.xlsx`: editable master workbook with `specs`, `parts`, and `pins` tabs.
- `data/raw/specs_extracted.json`: raw grouped extraction, retaining spreadsheet field names and provenance.
- `data/raw/README_extraction.md`: this extraction notes file.
- `data/components.json`: generated catalogue output. Do not edit by hand.
- `scripts/sheet_to_catalogue.py`: dependency-free converter from the workbook to `data/components.json`.

Run the converter from `Backend/`:

```bash
python scripts/sheet_to_catalogue.py
```

## Component inventory

The workbook has 20 component IDs:

- `esp32_devkit_v1`
- `arduino_uno_r3`
- `soil_cap_v12`
- `hc_sr04`
- `float_switch`
- `pir_hc_sr501`
- `pump_mini_5v`
- `buzzer_active_5v`
- `led_5mm_red`
- `res_220`
- `res_1k_2k`
- `res_10k` (added for the MOSFET gate)
- `irlz44n`
- `irf520_module`
- `relay_1ch_5v`
- `diode_1n4007`
- `psu_5v_2a`
- `batt_4aa`
- `breadboard_830`
- `jumper_set`

The combined `breadboard_830 + jumper_set` ID was split into two parts rows. The 10 kΩ gate resistor was added as a separate part.

## Workbook tabs

### specs

One row per spec/field. Columns are:

`component_id, field, value, unit, condition, source_file, page, verified`

The `condition` column contains datasheet test conditions moved out of `unit` (e.g. `VGS=10 V`). The source `field` names remain unchanged. Rule-engine field names are applied by the converter.

### parts

Columns are:

`component_id, name, category, manufacturer, part_number, price_inr, price_source, datasheet_file`

Prices and price sources are blank because no current seller quotations/price sources were supplied. Manufacturer fields are left blank where the physical manufacturer is not established by the supplied source (e.g. generic/cloned modules).

### pins

Columns are:

`component_id, pin_name, kind, voltage`

Only pin data directly supported by the supplied PDF references or official Arduino pinout documentation has been populated. The ESP32 rows describe ESP32-WROOM-32 module pin constraints; they are not a promise that every ESP32 DevKit V1 clone breaks out the same pins.

## Source-backed additions and limitations

### ESP32-WROOM-32 / ESP32 SoC

- `wifi`: supported; the module datasheet lists 802.11 b/g/n Wi-Fi.
- `forbidden_pins`: GPIO6–GPIO11 are connected to the module's integrated SPI flash and are not recommended for other uses (WROOM datasheet, printed page 10).
- `strapping_pins`: GPIO0, GPIO2, GPIO5, GPIO12 (MTDI), GPIO15 (MTDO) (WROOM datasheet, printed page 11).
- `input_only_pins`: GPIO34, GPIO35, GPIO36, GPIO39 (WROOM pin table, printed page 9).
- `adc1_pins` and `adc2_pins`: from the WROOM pin definition tables (printed pages 9–10).
- `operating_voltage_min/max` are retained in the raw sheet; the converter maps these to `module_supply_min/max`.
- `logic_voltage=3.3 V` is marked unverified because 3.3 V is the SoC DC-characteristics test supply and an engineering reference, not a universal carrier-board VIN specification.
- The SoC datasheet reports 40 mA typical high-level source current under stated test conditions, not a guaranteed maximum. This is recorded as `gpio_source_current_typical_ma`; `gpio_max_current_ma` remains blank.
- `board_vin_v` remains blank because the carrier-board VIN is seller/board-specific and is not specified by the WROOM module datasheet.

The combined `esp32_devkit_v1.pdf` contains the ESP32-WROOM-32 module datasheet first (46 pages), followed by the ESP32 Series SoC datasheet (78 pages). The SoC electrical-characteristics source is cited as page 98 in the combined PDF; WROOM source pages are its printed pages.

### Arduino Uno R3

- `digital_logic_reference_voltage` is retained in the raw sheet and mapped to `logic_voltage`.
- `adc_pins` is `A0` through `A5`, from the supplied Arduino Uno manual, page 10.
- `gpio_max_current_ma=20` comes from Arduino's official A000066 full pinout PDF, page 1: https://docs.arduino.cc/static/c57a658e0f7afad334f6f73e82dfd83d/A000066-full-pinout.pdf

The separate full-pinout PDF is an external source and was not part of the uploaded PDF bundle.

### PIR HC-SR501

The supplied Sunrom HC-SR501 reference lists a 5–20 VDC supply range and a 3.3 V output-high level. Raw fields remain as `supply_voltage_min/max` and `output_voltage_high`; the converter maps them to `supply_min`, `supply_max`, and `output_high_v`.

### MOSFET field mappings

The converter maps:
- `gate_threshold_voltage_max` -> `vgs_th_max`
- `drain_source_breakdown_voltage` / `drain_source_voltage_max` -> `vds_max`
- `continuous_drain_current_tc25c` -> `id_max_a`
- `logic_level_gate_drive` -> boolean `logic_level`

The IRLZ44N datasheet identifies logic-level gate drive, so its value is true. The IRF520 `logic_level=false` setting is a project rule override from the user's instruction and is marked `verified=false` in the raw sheet; it is not presented as a direct datasheet quote.

### Fields intentionally left blank

- Soil moisture sensor supply and output limits (`supply_min`, `supply_max`, `output_type`, `output_max_v`) are not in the supplied SEN0193 schematic. A DFRobot wiki print-to-PDF source is still needed.
- Pump `rated_voltage`, `rated_current_ma`, and `inductive` remain blank pending the exact seller listing/part label.
- PSU `voltage` and `max_current_a` remain blank pending its label or seller listing.
- ESP32 board `board_vin_v` and guaranteed `gpio_max_current_ma` remain blank for the reasons above.
- Generic/seller-specific component specs not covered by the uploaded PDF set remain empty; HC-SR04, float switch, active buzzer, LED and the generic resistors are Phase 2.

## JSON outputs

- `specs_extracted.json` is the raw extraction. It preserves source field names, units, conditions, source files, pages, and verification flags.
- `data/components.json` is generated by `sheet_to_catalogue.py`. It has one component entry per part row, part metadata, a pin list, and a `specs` dictionary using rule-engine names where mappings are configured.

## Test status

`Backend/tests/test_catalogue.py` was not present in the supplied workspace, and no `Component` schema/example entry was included with this update. The converter runs and emits valid JSON, but compatibility with the application's exact `Component` schema remains unverified until that test/schema is available.

## Expanded catalogue datasheets (supplied ahead of workbook rows)

The PDFs for the planned expansion parts are in `data/datasheets/` and mapped in
`data/datasheet_map.json` before their `specs`/`parts`/`pins` rows exist. Those ids are
"pending": `python -m Backend.app.datasheets` lists them and does not count them as errors.
Where each PDF came from, its SHA-256 and its known limits are in
`data/raw/datasheet_sources.csv`; read the `note` column before extracting specs (e.g. the SG90
sheet mixes in a different servo, the BSS138/LM2596/AMS1117/ESP8266 files cover the chip, not
the module). One file may serve several parts: the Yageo CFR datasheet is mapped to
`res_330`, `res_1k` and `res_4k7`.
