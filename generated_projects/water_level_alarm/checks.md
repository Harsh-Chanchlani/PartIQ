| Status | Rule | Parts | Message | Fix |
|---|---|---|---|---|
| ❔ UNKNOWN | R01_supply_voltage | BZ1 | missing spec: supply_min on BZ1 (buzzer_active_5v) |  |
| ❔ UNKNOWN | R01_supply_voltage | US1 | missing spec: supply_min on US1 (hc_sr04) |  |
| ❔ UNKNOWN | R02_logic_level | U1, US1 | US1 → U1.D2: missing spec: output_high_v on US1 (hc_sr04) |  |
| ❔ UNKNOWN | R03_gpio_current | BZ1 | missing spec: rated_current_ma on BZ1 (buzzer_active_5v) |  |
| ✅ PASS | R04_driver_rating |  | no drivers in this circuit |  |
| ✅ PASS | R05_flyback |  | no inductive loads |  |
| ✅ PASS | R06_common_ground | BZ1, U1, US1 | all grounds share one net |  |
| ✅ PASS | R07_adc_pin |  | no analog sensor outputs |  |
| ✅ PASS | R08_forbidden_pins | U1 | no forbidden or strapping pins used |  |
| ❔ UNKNOWN | R09_power_budget | U1, US1 | U1.+5V (VCC_5V): missing spec: max_current_a on U1 (arduino_uno_r3); missing spec: rated_current_ma on US1 (hc_sr04) |  |
| ✅ PASS | R10_unconnected_pins | BZ1 | BZ1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | LED1 | LED1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | R1 | R1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | U1 | U1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | US1 | US1: all required pins connected |  |
| ✅ PASS | R11_i2c_address_conflict |  | no I2C devices |  |
| ✅ PASS | R12_signal_level | U1, US1 | US1.ECHO → U1.D2: 5 V signal ≤ 5 V logic |  |
| ✅ PASS | R13_unresolved_connections |  | all connections come from catalogue data |  |
