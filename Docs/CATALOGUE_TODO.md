# Catalogue TODO (for whoever fills `component_specs.xlsx`)

The project templates in `Backend/data/projects/*.yaml` use the pin names below. Until they are in the workbook's **pins** tab, every wire that uses them is reported as a catalogue gap (`python scripts/demo_day3.py` lists them all). Nothing is guessed in code.

After editing the workbook, run `python scripts/sheet_to_catalogue.py` from `Backend/`, then `pytest`.

> **Status 2026-12-03:** sections 1 and 2 are done. Every template pin now resolves, and `demo_day3.py` reports 0 gaps. Sections 3–5 are still open.

## 1. ✅ Pins to add (pins tab: `component_id, pin_name, kind_code, voltage, kind`)

| component_id | pin_name → kind_code | Used by |
|---|---|---|
| `esp32_devkit_v1` | `3V3` → power_out (voltage 3.3), `GND` → gnd, `VIN` or `5V` → power_out (voltage 5, the USB 5 V rail) | all three templates (`@VLOGIC`, `@GND`, `@5V`) |
| `esp32_devkit_v1` | GPIO4, 13, 14, 16–19, 21–23, 25–27, 32, 33 → gpio | wider choice of output pins; today only pins named in the ADC spec lists can be used |
| `soil_cap_v12` | `VCC` → power_in, `GND` → gnd, `AOUT` → analog_out | irrigation |
| `pump_mini_5v` | `+` → power_in, `-` → terminal | irrigation |
| `psu_5v_2a` | `V+` → power_out (voltage 5), `GND` → gnd | irrigation |
| `res_220`, `res_10k` | `1` → terminal, `2` → terminal | irrigation, water level, motion light |
| `res_1k_2k` | `TOP` (free end of 1 kΩ), `MID` (1 kΩ–2 kΩ junction), `BOT` (free end of 2 kΩ) → terminal | water level (ESP32 ECHO divider) |
| `hc_sr04` | `VCC` → power_in, `TRIG` → digital_in, `ECHO` → digital_out, `GND` → gnd | water level |
| `buzzer_active_5v` | `+` → power_in, `-` → gnd | water level |
| `led_5mm_red` | `A` → terminal (anode), `C` → terminal (cathode) | water level, motion light |
| `float_switch` | `1`, `2` → terminal | not used yet (float-switch variant of water level) |

The LED, resistor and HC-SR04 names match Wokwi's part pins, which keeps the Day 4 `diagram.json` generator simple.

## 2. ✅ Pins to mark as unusable

- **`arduino_uno_r3`:** `D0, D1` are now in **`forbidden_pins`** (the USB serial RX/TX). The water-level demo now uses D2–D5.

## 3. Specs needed by the rule checks (specs tab, with source file and page)

These are the exact field names `Backend/app/rules.py` reads. Each missing one makes its rule report UNKNOWN.

| component_id | field (unit) | Rule that needs it |
|---|---|---|
| `soil_cap_v12` | `supply_min`, `supply_max` (V); `output_max_v` (V) | R01 supply at 3.3 V; R02 output safe for the ADC |
| `hc_sr04` | `supply_min`, `supply_max` (V); `output_high_v` (V); `rated_current_ma` (mA) | R01; R02 (5 V ECHO); R09 |
| `buzzer_active_5v` | `supply_min`, `supply_max` (V); `rated_current_ma` (mA) | R01; R03 GPIO current |
| `pump_mini_5v` | `supply_min`, `supply_max` (V); `rated_current_ma` (mA) | R01; R04 MOSFET rating; R09 PSU budget |
| `pir_hc_sr501` | `rated_current_ma` (mA) | R09 |
| `psu_5v_2a` | `max_current_a` (A) | R09 PSU budget |
| `esp32_devkit_v1` | `gpio_max_current_ma` (mA, an absolute max, not the typical 40 mA); `max_current_a` (A, what 3V3/VIN can supply); `logic_voltage` verified | R03; R09 |
| `arduino_uno_r3` | `max_current_a` (A, what +5V can supply) | R09 |
| `res_1k_2k` | `r_top_ohm` = 1000, `r_bottom_ohm` = 2000 (Ω) | R02 (ECHO divider output on ESP32) |
| every part | `required_pins` (comma list, e.g. `VCC, GND, AOUT`) | R10 unconnected pins |
| drivers (optional) | `has_flyback` = yes/no | R05 (a driver with built-in flyback needs no diode) |

## 4. Missing components

- **LED strip, 5 V or 12 V:** needed for the "LED strip via MOSFET" version of motion light. The template uses a single LED with a resistor until one is added.

## 5. Other data gaps

- **Prices:** `price_inr` and `price_source` are empty for all 20 parts. Selection then falls back to catalogue order, and the BOM total is unknown.
- **`wokwi_part`:** empty for the ESP32 (not yet checked for the other 19). Needed by the Wokwi generator.
- **Datasheets:** the IRLZ44N, HC-SR501 and SRD-05VDC PDFs give unusable citations (text unreadable, scanned, and Chinese respectively). Text-based English versions are needed.
