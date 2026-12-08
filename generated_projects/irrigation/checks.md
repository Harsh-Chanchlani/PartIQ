| Status | Rule | Parts | Message | Fix |
|---|---|---|---|---|
| ❔ UNKNOWN | R01_supply_voltage | M1 | missing spec: supply_min on M1 (pump_mini_5v) |  |
| ❔ UNKNOWN | R01_supply_voltage | S1 | missing spec: supply_min on S1 (soil_cap_v12) |  |
| ❔ UNKNOWN | R02_logic_level | S1, U1 | S1 → U1.GPIO32: missing spec: output_max_v on S1 (soil_cap_v12) |  |
| ✅ PASS | R03_gpio_current |  | no loads are driven directly by a GPIO |  |
| ❔ UNKNOWN | R04_driver_rating | M1, Q1 | missing spec: rated_current_ma on M1 (pump_mini_5v) |  |
| ✅ PASS | R04_driver_rating | Q1 | Q1 V_GS(th) ≤ 2 V works with 3.3 V logic |  |
| ✅ PASS | R05_flyback | M1 | D1 is across M1, cathode to + |  |
| ✅ PASS | R06_common_ground | PS1, S1, U1 | all grounds share one net |  |
| ✅ PASS | R07_adc_pin | S1, U1 | S1.AOUT → U1.GPIO32: ADC-capable |  |
| ✅ PASS | R08_forbidden_pins | U1 | no forbidden or strapping pins used |  |
| ❔ UNKNOWN | R09_power_budget | M1, PS1 | PS1.V+ (PUMP_POS): missing spec: max_current_a on PS1 (psu_5v_2a); missing spec: rated_current_ma on M1 (pump_mini_5v) |  |
| ❔ UNKNOWN | R09_power_budget | S1, U1 | U1.3V3 (VCC_LOGIC): missing spec: max_current_a on U1 (esp32_devkit_v1); missing spec: rated_current_ma on S1 (soil_cap_v12) |  |
| ✅ PASS | R10_unconnected_pins | D1 | D1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | M1 | M1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | PS1 | PS1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | Q1 | Q1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | R1 | R1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | R2 | R2: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | S1 | S1: all required pins connected |  |
| ✅ PASS | R10_unconnected_pins | U1 | U1: all required pins connected |  |
| ✅ PASS | R11_i2c_address_conflict |  | no I2C devices |  |
| ❔ UNKNOWN | R12_signal_level | S1, U1 | S1.AOUT → U1.GPIO32: missing spec: signal_voltage on S1 (soil_cap_v12) |  |
| ✅ PASS | R13_unresolved_connections |  | all connections come from catalogue data |  |
