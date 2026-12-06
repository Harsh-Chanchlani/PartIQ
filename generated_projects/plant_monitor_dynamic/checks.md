| Status | Rule | Parts | Message | Fix |
|---|---|---|---|---|
| ✅ PASS | R01_supply_voltage | M1 | M1 gets 3.3 V (allowed 2.4–5.5 V) |  |
| ✅ PASS | R01_supply_voltage | M2 | M2 gets 3.3 V (allowed 3–5 V) |  |
| ❔ UNKNOWN | R01_supply_voltage | S1 | missing spec: supply_min on S1 (soil_cap_v12) |  |
| ❔ UNKNOWN | R02_logic_level | S1, U1 | S1 → U1.GPIO32: missing spec: output_max_v on S1 (soil_cap_v12) |  |
| ✅ PASS | R03_gpio_current |  | no loads are driven directly by a GPIO |  |
| ✅ PASS | R04_driver_rating |  | no drivers in this circuit |  |
| ✅ PASS | R05_flyback |  | no inductive loads |  |
| ✅ PASS | R06_common_ground | M1, M2, S1, U1 | all grounds share one net |  |
| ✅ PASS | R07_adc_pin | S1, U1 | S1.AOUT → U1.GPIO32: ADC-capable |  |
| ✅ PASS | R08_forbidden_pins | U1 | no forbidden or strapping pins used |  |
| ❔ UNKNOWN | R09_power_budget | M1, M2, S1, U1 | U1.3V3 (VCC_LOGIC): missing spec: max_current_a on U1 (esp32_devkit_v1); missing spec: rated_current_ma on M1 (test_th_i2c); missing spec: rated_current_ma on M2 (test_light_i2c); missing spec: rated_current_ma on S1 (soil_cap_v12) |  |
| ❔ UNKNOWN | R10_unconnected_pins | M1, M2, S1, U1 | missing spec: required_pins on M1 (test_th_i2c), M2 (test_light_i2c), S1 (soil_cap_v12), U1 (esp32_devkit_v1) |  |
| ✅ PASS | R11_i2c_address_conflict | M1, M2 | I2C bus SDA: 2 devices with different addresses |  |
| ❔ UNKNOWN | R12_signal_level | S1, U1 | S1.AOUT → U1.GPIO32: missing spec: signal_voltage on S1 (soil_cap_v12) |  |
| ✅ PASS | R13_unresolved_connections |  | all connections come from catalogue data |  |
