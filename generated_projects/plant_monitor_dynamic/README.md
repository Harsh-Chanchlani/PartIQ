# Plant monitor (Mode B, dynamic)

> **Generated from the TEST fixture catalogue** (`Backend/tests/fixtures/modeb_overlay.json`).
> The real workbook has no capability or interface columns yet. Parts named "Test …" are made-up test data,
> and the I2C pin specs added to the ESP32 are unverified. Do not build from this.

Request: "I want to monitor my plant: soil moisture, air temperature and humidity, and light level, and see the readings over Wi-Fi."

- Mode: `dynamic`. Design status: **VALIDATED_WITH_WARNINGS**
- Pins: SDA → GPIO21, SCL → GPIO22, SOIL_MOISTURE → GPIO32
- Unsupported requests: none
- Firmware is only generated for verified template projects in this version. Wokwi diagrams are only generated for verified template projects in this version.

## Parts

- U1 `esp32_devkit_v1`: controller
- S1 `soil_cap_v12`: soil moisture
- M1 `test_th_i2c`: temperature
- M2 `test_light_i2c`: light

Files: `design.json` (the design IR), `result.json` (the full API response), `wiring.md`, `checks.md`, `bom.csv`, `explanation.md`.
Regenerate: `python scripts/generate_dynamic.py`.
