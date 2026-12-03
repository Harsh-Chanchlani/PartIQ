# ProtoPilot architecture

ProtoPilot is a **fixed pipeline**, not an agent. Every request goes through the same steps in the same order.
Only two of them call the LLM. Each step is timed and reported in `timings_ms`.

```mermaid
flowchart TD
    M["User message + chat history"] --> R["1 · Requirements<br/>requirements.py · LLM → JSON"]
    R -->|missing info| Q["Follow-up questions (max 3)"]
    R -->|complete| S["2 · Part selection<br/>selector.py · catalogue + Qdrant citations"]
    S --> P["3 · Pin assignment<br/>pins.py"]
    P --> C["4 · Circuit<br/>circuit.py · template connections → pin-level wiring"]
    C --> K["5 · Rule checks<br/>rules.py · R01–R10"]
    K --> G["6 · Generators<br/>firmware.py (Jinja) · wokwi.py · bom.py"]
    G --> E["7 · Explanation<br/>explain.py · LLM, from structured facts only"]
    E --> O["GenerateResponse"]
```

## Pipeline steps

| # | Step | Module | Input → output | LLM? |
|---|---|---|---|---|
| 1 | Requirements | `requirements.py` | free text + history → `Requirements` (project type, controller, Wi-Fi, power, budget, questions). Python post-rules cap questions at 3, fill defaults when the user says "you decide", and pick an ESP32 when Wi-Fi is needed. | **yes** |
| 2 | Part selection | `selector.py` | requirements + project template → one catalogue part per role, cheapest valid option first, with a reason, alternatives and datasheet citations from Qdrant (`citations.py`) | no |
| 3 | Pin assignment | `pins.py` | the controller's pin capabilities + the template's signal needs → `pin_map` (e.g. `MOISTURE → GPIO32`) | no |
| 4 | Circuit | `circuit.py` | template connections + pin map → explicit `ref.pin ↔ ref.pin` wiring with net names | no |
| 5 | Checks | `rules.py` | wiring + catalogue specs → `PASS / WARN / FAIL / UNKNOWN` per rule | no |
| 6 | Generators | `firmware.py`, `wokwi.py`, `bom.py` | the **same** pin map → `sketch.ino` + README, Wokwi `diagram.json` + simulation notes, BOM with an INR total | no |
| 7 | Explanation | `explain.py` | parts, reasons and FAIL/WARN checks only → beginner explanation under 250 words with build steps in a fixed order | **yes** |

`pipeline.generate()` runs steps 2–7. `POST /api/generate/from-chat` runs step 1 first, then stops with
questions if anything is missing. Errors map to `{error_code, message}`: impossible requirements give
`no_matching_parts` (422), impossible pin needs give `pin_assignment_failed` (422), and anything else gives a generic 500.

### Pin assignment rules (`pins.py`)

- Forbidden pins (ESP32 flash GPIO6–11, Uno D0/D1 serial) and reserved pins are never used.
- Input-only pins (ESP32 GPIO34–39) are never used as outputs.
- **With Wi-Fi on, analog inputs never go on ESP32 ADC2 pins.** ADC2 is shared with the radio, so the sensor reads
  garbage. That is why the irrigation moisture sensor lands on GPIO32 (ADC1), and R07 checks it again.
- Strapping pins are used last. Uno analog pins are used for digital needs only after the digital pins.
- Otherwise the lowest-numbered pin wins, so the output is deterministic.

## Why the LLM is only used for understanding and explanation

1. **Specs must be traceable.** Every number shown comes from `components.json`, which records the datasheet file
   and page. An LLM would make up plausible specs that no one can trace to a source.
2. **Wiring must be right every time.** A wrong pin can destroy a board. Pin choice and compatibility are small,
   rule-bound problems, and plain Python solves them exactly, the same way on every run, and is unit-tested.
3. **Missing data must stay visible.** If a spec is unknown, the rule says UNKNOWN. An LLM tends to "fill in" a likely
   value and report PASS.
4. **It works without the HPC.** With `LLM_MODE=mock` every LLM call returns a fixture, so the tests and a demo run
   offline. If the live LLM fails during the explanation, the pipeline falls back to a deterministic explanation.
5. **Guarded explanation.** The explanation prompt receives only structured facts. A reply containing a
   number with a unit (e.g. "12 V") that isn't in those facts is rejected and replaced by the fallback text.

The LLM is good at what remains: turning "my plants keep dying when I travel" into
`{project_type: irrigation, wifi: true}`, and explaining the result in plain language.

## The 10 rules (`rules.py`)

Every rule returns **UNKNOWN, never PASS, when a spec it needs is missing**. The message names the missing field.
A rule that crashes is reported as UNKNOWN instead of stopping the pipeline.

| Rule | Checks | FAIL / WARN when | Catalogue fields read |
|---|---|---|---|
| R01 supply voltage | each powered pin's net voltage is within the part's supply range | FAIL: voltage outside min–max | `supply_min`, `supply_max` |
| R02 logic level | signals into a controller pin do not exceed its logic voltage (divider ratios are computed) | FAIL: e.g. 5 V HC-SR04 ECHO straight into a 3.3 V ESP32 | `logic_voltage`, `output_high_v` / `output_max_v`, `r_top_ohm`, `r_bottom_ohm` |
| R03 GPIO current | a load wired straight to a GPIO stays within the pin's current limit | FAIL: inductive load (pump) on a GPIO, or load current > limit | `rated_current_ma` (…), `gpio_max_current_ma` |
| R04 driver rating | the MOSFET's current rating covers its load, and it turns on at the controller's logic voltage | FAIL: load > rating, or V_GS(th) > logic V. WARN: not a logic-level part, or it switches nothing | `max_current_a` / `id_max_a`, `vgs_th_max`, `logic_level` |
| R05 flyback | inductive loads have a reverse diode, cathode to + (or a driver with built-in flyback) | FAIL: diode backwards (shorts the supply). WARN: no diode | `has_flyback` |
| R06 common ground | all ground pins are on one net | FAIL: separate ground nets, or a ground pin left unconnected | pin kinds (`gnd`) |
| R07 ADC pin | analog outputs land on an ADC-capable pin, and not ADC2 while Wi-Fi is on | FAIL: not an ADC pin, or ADC2 with Wi-Fi. WARN: analog output not wired | `adc1_pins`, `adc2_pins`, pin kinds |
| R08 forbidden pins | no connections to flash or reserved pins | FAIL: forbidden pin. WARN: strapping pin | `forbidden_pins`, `strapping_pins` |
| R09 power budget | summed known load currents per supply stay within its rating | FAIL: over budget | `rated_current_ma` (…), `max_current_a` (…) |
| R10 unconnected pins | every pin in a part's `required_pins` is wired | WARN: required pin loose | `required_pins` |

The generated circuits for all three projects have **0 FAIL** (`test_generated_circuits_have_no_fail`).
FAIL cases are covered by hand-built circuits in `Backend/tests/test_rules.py`: a pump on a GPIO, a sensor on ADC2
with Wi-Fi, split grounds, a 5 V echo into 3.3 V, a reversed diode and more.

## Data formats

All data lives in `Backend/data/`.

### `components.json`: the curated catalogue

Generated from `raw/component_specs.xlsx` by `Backend/scripts/sheet_to_catalogue.py` (do not edit it by hand).
Schema: `Component` in `Backend/app/schemas.py`.

```json
{
  "schema_version": 3,
  "components": [{
    "id": "pir_hc_sr501", "name": "HC-SR501 PIR sensor",
    "category": "motion_sensor", "category_label": "Sensor",
    "price_inr": null, "price_source": null,
    "datasheet_file": "pir_hc_sr501.pdf",
    "pins": [
      {"name": "VCC", "kind": "power_in", "voltage": null, "voltage_note": "5–20 VDC"},
      {"name": "OUT", "kind": "digital_out", "voltage": 3.3, "voltage_note": "3.3 V when HIGH"}
    ],
    "specs": {
      "supply_min": {"value": 5, "unit": "V", "source_file": "pir_hc_sr501.pdf",
                     "source_page": 2, "page_ref": "2", "verified": true, "source_field": "supply_voltage_min"}
    }
  }]
}
```

- Unknown values are `null`. `verified: true` requires a value, a file and a page.
- A price needs a `price_source`.
- Pin `kind` is one of `power_in, power_out, gnd, analog_out, digital_out, digital_in, gpio, adc, pwm, terminal, reserved`.
- `datasheet_map.json` maps a component id to its PDF(s) in `datasheets/` for ingestion and citations.

### `projects/<type>.yaml`: project templates

```yaml
name: Automatic irrigation
roles:                                   # one part per role, chosen by category
  controller:      {category: microcontroller, ref: U1}
  moisture_sensor: {category: soil_sensor, ref: S1, signal: analog}
  gate_resistor:   {category: resistor, component: res_220, ref: R1}    # pins an exact part
  flyback:         {category: diode, ref: D1, optional_if: driver_has_flyback}
connections:                             # [role.PIN, role.PIN, NET] (+ optional condition)
  - [moisture_sensor.AOUT, controller.@ADC, MOISTURE]
  - [moisture_sensor.VCC,  controller.@VLOGIC, VCC_LOGIC]
firmware_template: irrigation.ino.j2
firmware_params: {DRY_THRESHOLD: 2500, WET_THRESHOLD: 1800, PUMP_MAX_ON_MS: 10000}
```

- `@ADC`, `@DIN` and `@DOUT` are signal pins chosen by `pins.py`.
- `@VLOGIC`, `@5V` and `@GND` are controller rails looked up in the catalogue.
- `when: logic_3v3 | logic_5v` adds a role or connection only for matching controllers (e.g. the echo divider on an ESP32).
- `optional_if: <role>_has_<spec>` drops a role when that spec is true. Unknown keeps the part.

### `wokwi_map.json`: catalogue part → Wokwi part

```json
"pump_mini_5v": {
  "type": "wokwi-led", "substitute": true,
  "pin_map": {"+": "A", "-": "C"}, "attrs": {"color": "red"},
  "rewire": {"+": "driver_input", "-": "ground"},
  "note": "LED lights when the pump would run…",
  "source": "hand-verified irrigation diagram"
},
"res_1k_2k": {"type": null, "substitute": true, "short": [["TOP", "MID"]], "note": "Divider not simulated…"}
```

- `type: null` means the part is left out of the simulation and listed in the simulation notes.
- `rewire` moves a substitute's pins onto the driver's input net or ground, so the LED shows when the pump would run.
- `short` replaces a part with a wire.
- Board entries add `gpio_prefixes` (`GPIO32 → "32"`) and the `$serialMonitor` TX/RX wiring.
- A pin with no confirmed Wokwi name is left unconnected and noted. The diagram is built from the same pin map as
  the firmware, and a test checks that every board pin in `diagram.json` matches a `#define` in the sketch.

## Module map

| Module | Role |
|---|---|
| `config.py` | pydantic-settings, reads `.env` → `Backend/.env` → environment |
| `llm.py` | OpenAI-compatible client: mock/live, JSON validation with one retry, `<think>` stripping, safe health check |
| `schemas.py` | all Pydantic models shared by the pipeline and the API |
| `catalogue.py`, `datasheets.py` | catalogue loader; datasheet map and multi-PDF page resolution |
| `ingest.py`, `citations.py` | wraps PartIQ ingestion (`Backend/Ingestion`, `Backend/retrieval`, unchanged); Qdrant lookup per component |
| `projects.py` | template loading and validation |
| `inventory.py` | "use what I have": which templates the owned parts cover, missing parts, extra cost |
| `pipeline.py`, `main.py` | orchestration with timings; FastAPI routes and error handling |
