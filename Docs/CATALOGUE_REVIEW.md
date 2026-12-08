# Catalogue review: drafted specs

Generated 2026-12-08 by `Backend/scripts/merge_catalogue_additions.py` on branch `data/catalogue-expansion`. Every row below is in `Backend/data/raw/component_specs.xlsx` with `verified = FALSE` and `extraction_method = llm_draft`. Values were read from the LOCAL PDFs in `Backend/data/datasheets/` with PyMuPDF (no web). Page = page number inside that PDF file.

**How to review:** open the PDF at the page, check value, unit and condition against the quote, then set `verified` to TRUE in the workbook (or fix the row) and re-run `python scripts/sheet_to_catalogue.py` from `Backend/`. `chip_*` fields are deliberately not read by the rule checks: they describe the IC, not the breakout board.

| ✓ | Part | Field | Value | Unit | PDF | Page | Quote (as read) |
|---|---|---|---|---|---|---|---|
| ☐ | `sg90_servo` | `supply_min` | 4.8 | V | sg90_servo__towerpro_sg90_compiled_spec_sheets.pdf | 4 | “OPERATING VOLTAGE: 4.8V~6.0V” |
| ☐ | `sg90_servo` | `supply_max` | 6.0 | V | sg90_servo__towerpro_sg90_compiled_spec_sheets.pdf | 4 | “OPERATING VOLTAGE: 4.8V~6.0V” |
| ☐ | `dht22` | `supply_min` | 3.3 | V | dht22__aosong_am2302_datasheet.pdf | 4 | “The power supply range of AM2302 is 3.3-5.5V,5.0V” |
| ☐ | `dht22` | `supply_max` | 5.5 | V | dht22__aosong_am2302_datasheet.pdf | 4 | “The power supply range of AM2302 is 3.3-5.5V,5.0V” |
| ☐ | `ds18b20_probe` | `supply_min` | 3.0 | V | ds18b20_probe__analog_devices_ds18b20_datasheet.pdf | 2 | “Supply Voltage VDD Local power (Note 1) +3.0 +5.5 V” |
| ☐ | `ds18b20_probe` | `supply_max` | 5.5 | V | ds18b20_probe__analog_devices_ds18b20_datasheet.pdf | 2 | “Supply Voltage VDD Local power (Note 1) +3.0 +5.5 V” |
| ☐ | `ds18b20_probe` | `operating_current_ma` | 1.5 | mA | ds18b20_probe__analog_devices_ds18b20_datasheet.pdf | 2 | “Active Current IDD VDD = 5V (Note 9) 1 1.5 mA” |
| ☐ | `ttp223_touch` | `supply_min` | 2.0 | V | ttp223_touch__tontek_ttp223-ba6_datasheet.pdf | 3 | “Operating Voltage VDD 2.0 3 5.5 V” |
| ☐ | `ttp223_touch` | `supply_max` | 5.5 | V | ttp223_touch__tontek_ttp223-ba6_datasheet.pdf | 3 | “Operating Voltage VDD 2.0 3 5.5 V” |
| ☐ | `ttp223_touch` | `chip_operating_current_ua` | 3.0 | µA | ttp223_touch__tontek_ttp223-ba6_datasheet.pdf | 3 | “Operating Current IOP VDD=3V - 1.5 3.0 at low power mode uA” |
| ☐ | `ssd1306_oled` | `chip_logic_supply_min` | 1.65 | V | ssd1306_oled__solomon_systech_ssd1306_datasheet.pdf | 48 | “VDD Logic Supply Voltage - 1.65 - 3.3” |
| ☐ | `ssd1306_oled` | `chip_logic_supply_max` | 3.3 | V | ssd1306_oled__solomon_systech_ssd1306_datasheet.pdf | 48 | “VDD Logic Supply Voltage - 1.65 - 3.3” |
| ☐ | `lcd1602_i2c` | `chip_supply_min` | 2.7 | V | lcd1602_i2c__hitachi_hd44780u_controller_datasheet.pdf | 48 | “DC Characteristics (VCC = 2.7 to 4.5 V, Ta = –30 to +75°C*3)” |
| ☐ | `lcd1602_i2c` | `chip_supply_max` | 5.5 | V | lcd1602_i2c__hitachi_hd44780u_controller_datasheet.pdf | 51 | “DC Characteristics (VCC = 4.5 to 5.5 V, Ta = –30 to +75°C*3)” |
| ☐ | `lcd1602_i2c` | `chip_supply_current_max_ua` | 600 | µA | lcd1602_i2c__hitachi_hd44780u_controller_datasheet.pdf | 51 | “Power supply current ICC — 350 600 µA Rf oscillation, 10, 14” |
| ☐ | `lcd1602_i2c` | `expander_supply_min` | 2.5 | V | lcd1602_i2c__ti_pcf8574_io_expander_datasheet.pdf | 4 | “VCC Supply voltage 2.5 6 V” |
| ☐ | `lcd1602_i2c` | `expander_supply_max` | 6 | V | lcd1602_i2c__ti_pcf8574_io_expander_datasheet.pdf | 4 | “VCC Supply voltage 2.5 6 V” |
| ☐ | `bh1750_module` | `chip_supply_min` | 2.4 | V | bh1750_module__rohm_bh1750fvi_datasheet.pdf | 1 | “VCC Voltage Vcc 2.4 3.0 3.6 V” |
| ☐ | `bh1750_module` | `chip_supply_max` | 3.6 | V | bh1750_module__rohm_bh1750fvi_datasheet.pdf | 1 | “VCC Voltage Vcc 2.4 3.0 3.6 V” |
| ☐ | `bh1750_module` | `chip_supply_current_max_ua` | 190 | µA | bh1750_module__rohm_bh1750fvi_datasheet.pdf | 2 | “Supply Current Icc1 － 120 190 µA Ev = 100 lx ※1” |
| ☐ | `bme280_module` | `chip_supply_min` | 1.71 | V | bme280_module__bosch_bme280_product_flyer.pdf | 1 | “Supply voltage VDD 1.71 ... 3.6 V” |
| ☐ | `bme280_module` | `chip_supply_max` | 3.6 | V | bme280_module__bosch_bme280_product_flyer.pdf | 1 | “Supply voltage VDD 1.71 ... 3.6 V” |
| ☐ | `bmp280_module` | `chip_supply_min` | 1.71 | V | bmp280_module__bosch_bmp280_datasheet.pdf | 7 | “Sensor supply voltage VDD ripple max. 50mVpp 1.71 1.8 3.6 V” |
| ☐ | `bmp280_module` | `chip_supply_max` | 3.6 | V | bmp280_module__bosch_bmp280_datasheet.pdf | 7 | “Sensor supply voltage VDD ripple max. 50mVpp 1.71 1.8 3.6 V” |
| ☐ | `bmp280_module` | `chip_peak_current_max_ua` | 1120 | µA | bmp280_module__bosch_bmp280_datasheet.pdf | 7 | “Peak current Ipeak during pressure 720 1120 µA” |
| ☐ | `vl53l0x_module` | `chip_supply_min` | 2.6 | V | vl53l0x_module__st_vl53l0x_datasheet.pdf | 19 | “Voltage (AVDD) 2.6 2.8 3.5” |
| ☐ | `vl53l0x_module` | `chip_supply_max` | 3.5 | V | vl53l0x_module__st_vl53l0x_datasheet.pdf | 19 | “Voltage (AVDD) 2.6 2.8 3.5” |
| ☐ | `vl53l0x_module` | `chip_peak_current_ma` | 40 | mA | vl53l0x_module__st_vl53l0x_datasheet.pdf | 20 | “3. Peak current (including VCSEL) can reach 40 mA.” |
| ☐ | `ws2812b_strip` | `supply_min` | 3.7 | V | ws2812b_strip__worldsemi_ws2812b-v5_datasheet.pdf | 2 | “Power supply voltage VDD +3.7~+5.3 V” |
| ☐ | `ws2812b_strip` | `supply_max` | 5.3 | V | ws2812b_strip__worldsemi_ws2812b-v5_datasheet.pdf | 2 | “Power supply voltage VDD +3.7~+5.3 V” |
| ☐ | `ws2812b_strip` | `quiescent_current_per_led_ma` | 0.6 | mA | ws2812b_strip__worldsemi_ws2812b-v5_datasheet.pdf | 3 | “Quiescent Current(center value): 0.6mA” |
| ☐ | `ws2812b_strip` | `led_test_current_per_color_ma` | 12 | mA | ws2812b_strip__worldsemi_ws2812b-v5_datasheet.pdf | 3 | “Brightness IV Green 600 780 1000 mcd 12mA” |
| ☐ | `ws2812b_strip` | `data_input_high_min_ratio_vdd` | 0.63 |  | ws2812b_strip__worldsemi_ws2812b-v5_datasheet.pdf | 3 | “High Voltage Input VIH 0.63VDD —— VDD+0.7V V DIN，SET” |
| ☐ | `arduino_nano` | `board_vin_min` | 7 | V | arduino_nano__arduino_nano_a000005_user_manual.pdf | 2 | “7-15V unregulated external power supply (pin 30)” |
| ☐ | `arduino_nano` | `board_vin_max` | 15 | V | arduino_nano__arduino_nano_a000005_user_manual.pdf | 2 | “7-15V unregulated external power supply (pin 30)” |
| ☐ | `nodemcu_esp8266` | `gpio_max_current_ma` | 12 | mA | nodemcu_esp8266__espressif_esp8266ex_soc_datasheet.pdf | 24 | “IMAX - - - 12 mA” |
| ☐ | `nodemcu_esp8266` | `chip_supply_min` | 2.5 | V | nodemcu_esp8266__espressif_esp8266ex_soc_datasheet.pdf | 7 | “Operating Voltage 2.5 V ~ 3.6 V” |
| ☐ | `nodemcu_esp8266` | `chip_supply_max` | 3.6 | V | nodemcu_esp8266__espressif_esp8266ex_soc_datasheet.pdf | 7 | “Operating Voltage 2.5 V ~ 3.6 V” |
| ☐ | `nodemcu_esp8266` | `chip_operating_current_avg_ma` | 80 | mA | nodemcu_esp8266__espressif_esp8266ex_soc_datasheet.pdf | 7 | “Operating Current Average value: 80 mA” |
| ☐ | `nodemcu_esp8266` | `chip_adc_input_max_v` | 1.0 | V | nodemcu_esp8266__espressif_esp8266ex_soc_datasheet.pdf | 22 | “The input voltage range is 0 to 1.0 V when TOUT is connected to external” |
| ☐ | `lm2596_buck` | `chip_vin_min` | 4.5 | V | lm2596_buck__ti_lm2596_datasheet.pdf | 5 | “Supply voltage 4.5 40 V” |
| ☐ | `lm2596_buck` | `chip_vin_max` | 40 | V | lm2596_buck__ti_lm2596_datasheet.pdf | 5 | “Supply voltage 4.5 40 V” |
| ☐ | `lm2596_buck` | `chip_vout_min` | 1.2 | V | lm2596_buck__ti_lm2596_datasheet.pdf | 1 | “Adjustable version output voltage range: 1.2-V to 37-V ±4% maximum over line and load conditions” |
| ☐ | `lm2596_buck` | `chip_vout_max` | 37 | V | lm2596_buck__ti_lm2596_datasheet.pdf | 1 | “Adjustable version output voltage range: 1.2-V to 37-V ±4% maximum over line and load conditions” |
| ☐ | `lm2596_buck` | `chip_max_current_a` | 3 | A | lm2596_buck__ti_lm2596_datasheet.pdf | 1 | “3-A output load current” |
| ☐ | `ams1117_3v3` | `chip_vin_abs_max_v` | 15 | V | ams1117_3v3__ams_ams1117_regulator_datasheet.pdf | 2 | “Input Voltage 15V” |
| ☐ | `ams1117_3v3` | `dropout_max_v` | 1.3 | V | ams1117_3v3__ams_ams1117_regulator_datasheet.pdf | 3 | “Dropout Voltage ... IOUT = 0.8A (Note 4) 1.1 1.3 V” |
| ☐ | `ams1117_3v3` | `chip_max_current_a` | 1 | A | ams1117_3v3__ams_ams1117_regulator_datasheet.pdf | 1 | “Output Current of 1A” |
| ☐ | `level_shifter_4ch` | `chip_vgs_th_max_v` | 1.5 | V | level_shifter_4ch__onsemi_bss138_mosfet_datasheet.pdf | 2 | “VGS(th) Gate Threshold Voltage VDS = VGS, ID = 1 mA 0.8 1.3 1.5 V” |
| ☐ | `res_330` | `power_rating_w` | 0.25 | W | res_330_1k_4k7__yageo_cfr_series_carbon_film_datasheet.pdf | 2 | “-25 = 1/4W” |
| ☐ | `res_1k` | `power_rating_w` | 0.25 | W | res_330_1k_4k7__yageo_cfr_series_carbon_film_datasheet.pdf | 2 | “-25 = 1/4W” |
| ☐ | `res_4k7` | `power_rating_w` | 0.25 | W | res_330_1k_4k7__yageo_cfr_series_carbon_film_datasheet.pdf | 2 | “-25 = 1/4W” |
| ☐ | `cap_100nf` | `voltage_rating_v` | 50 | V | cap_100nf__murata_grm188r71h104ka93_mlcc_datasheet.pdf | 1 | “GRM188R71H104KA93_ (0603, X7R:EIA, 0.1uF, DC50V)” |
| ☐ | `esp32_devkit_v1` | `supply_current_required_min_a` | 0.5 | A | esp32_devkit_v1__esp32-wroom-32_module_datasheet.pdf | 26 | “IV DD Current delivered by external power supply 0.5 - - A” |

54 drafted values. Conditions (module vs chip, test conditions, caveats) are in the workbook's `condition` column.

## Parts that can be promoted to Tier A once reviewed

Tier A = auto-selectable with complete data. A part qualifies when its pins and `required_pins` are in the workbook and the values the rule checks read (supply range, load current where relevant) are drafted from its datasheet. Promote by setting `tier` to A after verifying the rows above.

| Part | Why it qualifies | Still check |
|---|---|---|
| `ds18b20_probe` | supply 3.0-5.5 V and active current 1.5 mA from the datasheet; pins + required_pins | pull-up value (4.7 k) on DQ |
| `dht22` | supply 3.3-5.5 V from the datasheet; pins + required_pins | add the current with its unit (p.2 table) first |
| `ttp223_touch` | supply 2.0-5.5 V (IC wired straight to VCC on typical modules); pins + required_pins | confirm your module has no regulator; module current |
| `ws2812b_strip` | supply 3.7-5.3 V, data threshold 0.63 x VDD; pins + required_pins | heading of the VDD table (operating vs absolute max); strip current budget |
| `sg90_servo` | supply 4.8-6.0 V; pins + required_pins | add the stall current (seller sheet) before power-budget checks rely on it |
| `res_330 / res_1k / res_4k7` | passive, 1/4 W rating from the series datasheet; pins + required_pins | tolerance of the bought parts |
| `cap_100nf` | passive, 50 V rating (if it is the Murata part); pins + required_pins | that the bought part is GRM188R71H104KA93 |
| `push_button_6mm` | passive input; pins + required_pins | nothing rule-critical |

Not yet: the I2C breakouts (`ssd1306_oled`, `lcd1602_i2c`, `bh1750_module`, `bme280_module`, `bmp280_module`, `vl53l0x_module`) need the MODULE supply range; the boards (`arduino_nano`, `nodemcu_esp8266`) need GPIO current / board limits; power modules (`lm2596_buck`, `ams1117_3v3`) need module ratings; the 9 suggested parts have no datasheet yet.

## Values NOT in the local PDFs (left out, not guessed)

| Part | What is missing |
|---|---|
| `sg90_servo` | Operating / stall current: not in the local PDF (spec sheets list torque, speed, voltage only). |
| `dht22` | Current: table 2 (p.2) shows 1200 (measuring) / 600 (average) but the unit is not in the PDF text layer; read the table and add with its unit. Data-line output_high_v: not stated (open-drain with pull-up). |
| `ttp223_touch` | Module current (IC + indicator LED): not in the IC datasheet. |
| `ssd1306_oled` | Module supply range and current (module adds a regulator + charge pump); on-board regulator / pull-up voltage: needs the module schematic. |
| `lcd1602_i2c` | Module current including backlight, and the backpack pull-up voltage: needs the backpack schematic / seller page. |
| `bh1750_module` | GY-302 module supply range (has a regulator on most boards): needs the module page. |
| `bme280_module` | Module supply range and current; only a 2-page product flyer is local (no full datasheet). |
| `bmp280_module` | Module supply range (3.3 V-only vs regulated boards differ). |
| `vl53l0x_module` | Module supply range (most breakouts regulate to 2.8 V and level-shift I2C) and average ranging current (the table row is cut in the text layer). |
| `ws2812b_strip` | Current per LED at full white is not stated (only 12 mA per colour as a test condition). |
| `ldr_module` | No local PDF. |
| `dfplayer_mini` | No local PDF. |
| `soil_cap_v12` | Supply range and current: the local PDF is only the SEN0193 schematic. |
| `hc_sr04` | No local PDF. |
| `float_switch` | No local PDF. |
| `pump_mini_5v` | No local PDF (rated voltage, current, inductive). |
| `buzzer_active_5v` | No local PDF. |
| `led_5mm_red` | No local PDF. |
| `relay_1ch_5v` | Module supply range: the Songle relay PDF gives the coil only (5 V nominal, pickup <= 75 %); load current is already covered by the existing coil-current row (71.4 mA). |
| `arduino_nano` | gpio_max_current_ma: the manual's power table says 'TBC'. |
| `nodemcu_esp8266` | Board VIN range and the A0 input range of the board (divider): not in the SoC datasheet. |
| `lm2596_buck` | Module ratings (input capacitor voltage, continuous current without heatsink). |
| `ams1117_3v3` | Recommended operating input max (only the 15 V absolute maximum is given). |
| `level_shifter_4ch` | LV/HV ranges and max frequency of the board: needs the board maker's guide. |
| `res_330 / res_1k / res_4k7` | Tolerance: the series offers ±2 % and ±5 % (suffix letter); the part numbers do not say which. |
| `cap_100nf / cap_100uf` | 100 µF voltage rating: the RS Pro series lists 16-63 V variants of 100 µF; the bought one is unknown. |
| `esp32_devkit_v1` | 3V3 rail capacity and board VIN of the DevKit carrier: not in the module datasheet. |
| `arduino_uno_r3` | 5V / 3V3 rail max current: the manual prints 'xx mA'. |
| `psu_5v_2a` | No local PDF (adapter label / seller page). |
| `batt_4aa` | No local PDF (cell chemistry decides 6 V alkaline vs 4.8 V NiMH). |

## Datasheets still to obtain (nothing was downloaded)

From the `downloads` tab of `catalogue_additions.xlsx`. Save each PDF into `Backend/data/datasheets/` as `<component_id>__<maker>_<part>_datasheet.pdf`, add it to `datasheet_map.json`, then run `python scripts/ingest_datasheets.py`.

| Part | Component id | Best source |
|---|---|---|
| HC-SR04 ultrasonic | `hc_sr04` | ElecFreaks / SparkFun-hosted HC-SR04 datasheet |
| Vertical float switch | `float_switch` | Seller page saved as PDF (rating, max voltage/current) |
| Mini submersible pump | `pump_mini_5v` | Seller page saved as PDF (rated V, current) |
| Active buzzer 5 V | `buzzer_active_5v` | Maker datasheet (e.g. CUI Devices) or seller page |
| 5 mm red LED | `led_5mm_red` | Kingbright (or similar) datasheet |
| 5 V 2 A adapter | `psu_5v_2a` | Adapter label photo / seller page as PDF |
| 4xAA pack | `batt_4aa` | Energizer/Duracell AA cell datasheet + holder seller page |
| Resistors | `res_220 / res_1k_2k / res_10k` | Yageo CFR series datasheet (one PDF covers all values) |
| 5 V DC fan | `fan_5v_dc` | Seller page / fan maker datasheet |
| BC547 | `npn_bc547` | onsemi or Diodes Inc datasheet |
| 2N2222 | `npn_2n2222` | onsemi PN2222A/2N2222A datasheet |
| Reed switch | `reed_switch` | Maker datasheet (e.g. Littelfuse/Standex) or seller page |
| LDR module (LM393) | `ldr_module` | LM393 datasheet (TI) + seller page |
| TP4056 module | `tp4056_module` | TP4056 datasheet + DW01A datasheet + module seller page |
| 18650 holder | `holder_18650` | Seller page |
| 6 V solar panel | `solar_panel_6v` | Seller page (Voc, Isc, W) |
| DFPlayer Mini | `dfplayer_mini` | DFRobot DFR0299 wiki / manual |
| 8 ohm 3 W speaker | `speaker_8ohm_3w` | Seller page |

## Merge report

- parts added: 32 (sg90_servo, dht22, ds18b20_probe, res_330, res_1k, res_4k7, push_button_6mm, ttp223_touch, ssd1306_oled, lcd1602_i2c, arduino_nano, nodemcu_esp8266, lm2596_buck, ams1117_3v3, bh1750_module, bme280_module, bmp280_module, vl53l0x_module, ws2812b_strip, level_shifter_4ch, cap_100nf, cap_100uf, fan_5v_dc, npn_bc547, npn_2n2222, reed_switch, ldr_module, tp4056_module, holder_18650, solar_panel_6v, dfplayer_mini, speaker_8ohm_3w)
- parts updated (capabilities / interface / i2c_address / signal_voltage only): 20
- pins added: 165 (exact duplicates skipped: 0)
- specs_draft rows added: 69; PDF drafts added: 54
- skipped (already defined): none
- new parts without a local datasheet: `fan_5v_dc`, `npn_bc547`, `npn_2n2222`, `reed_switch`, `ldr_module`, `tp4056_module`, `holder_18650`, `solar_panel_6v`, `dfplayer_mini`, `speaker_8ohm_3w`

## Other findings

- **PIR datasheet is a scan.** `pir_hc_sr501__hc-sr501_pir_module_datasheet.pdf` has no text layer (7 pages, images
  only), so `ingest_datasheets.py` rejects it ("no extractable text") and it cannot be cited. Either OCR it
  (install `tesseract`, set `PDF_USE_OCR=true`, re-run the ingest) or replace it with a text PDF. Every other local
  PDF was already indexed (skipped as unchanged).
- **The 69 `specs_draft` rows also need a human check.** `required_pins` and the board pin constraints (I2C/PWM
  pins, forbidden/strapping pins of the Nano and NodeMCU) are project rules and pinout facts from the additions file,
  not read from a PDF here; they carry `extraction_method = additions_draft`.
- **Counts:** the additions README says 31 new parts (22 + 9 suggested); `parts_new` actually holds 32
  (22 with local datasheets + 10 suggested). All 32 were merged. The catalogue now has **52** components
  (20 Tier A, 32 Tier B).
- **Empty placeholder rows stay.** The master already had value-less rows such as `soil_cap_v12.supply_min` and
  `esp32_devkit_v1.board_vin_v` (with a "not specified" note). The converter skips empty values, so they do not
  clash with new rows; fill them in place when the data arrives.
- **Effect on the template projects:** with `required_pins` and `hc_sr04.signal_voltage` present, checks that were
  UNKNOWN now PASS (R10 unconnected pins in all three templates, R12 signal level in the water-level alarm). No new
  WARN or FAIL; wiring, sketches, BOM and diagrams are byte-identical. The snapshots in `generated_projects/` were
  regenerated with `scripts/generate_projects.py`.
