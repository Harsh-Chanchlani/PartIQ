| Status | Rule | Parts | Message | Fix |
|---|---|---|---|---|
| ✅ PASS | R01_supply_voltage | PIR1 | PIR1 gets 5 V (allowed 5–20 V) |  |
| ✅ PASS | R02_logic_level | PIR1, U1 | PIR1 → U1.GPIO4: 3.3 V ≤ 3.3 V logic |  |
| ✅ PASS | R03_gpio_current |  | no loads are driven directly by a GPIO |  |
| ✅ PASS | R04_driver_rating |  | no drivers in this circuit |  |
| ✅ PASS | R05_flyback |  | no inductive loads |  |
| ✅ PASS | R06_common_ground | PIR1, U1 | all grounds share one net |  |
| ✅ PASS | R07_adc_pin |  | no analog sensor outputs |  |
| ✅ PASS | R08_forbidden_pins | U1 | no forbidden or strapping pins used |  |
| ❔ UNKNOWN | R09_power_budget | PIR1, U1 | U1.VIN (VCC_5V): missing spec: max_current_a on U1 (esp32_devkit_v1); missing spec: rated_current_ma on PIR1 (pir_hc_sr501) |  |
| ✅ PASS | R10_unconnected_pins | LED1 | LED1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | PIR1 | PIR1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | R1 | R1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | U1 | U1: all required pins connected |  |
| ✅ PASS | R11_i2c_address_conflict |  | no I2C devices |  |
| ✅ PASS | R12_signal_level | PIR1, U1 | PIR1.OUT → U1.GPIO4: 3.3 V signal ≤ 3.3 V logic |  |
| ✅ PASS | R13_unresolved_connections |  | all connections come from catalogue data |  |
