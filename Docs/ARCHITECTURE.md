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
    C --> K["5 · Rule checks<br/>rules.py · R01–R13"]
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

## NextGen: Mode A vs Mode B (`Backend/app/design/`)

`POST /api/design/from-chat` decomposes the chat first. The older routes (`/api/chat`, `/api/generate`, `/api/generate/from-chat`) are unchanged.

```mermaid
flowchart TD
    M["Chat"] --> D["decompose.py · LLM → Decomposition<br/>capability enum = what Tier A parts offer"]
    D -->|questions| Q["NEEDS_CLARIFICATION"]
    D -->|"template matches and covers every capability"| A["Mode A: pipeline.generate (unchanged)"]
    D -->|otherwise| B["Mode B: dynamic.py"]
    B --> B1["roles per capability · catalogue.by_capability(tier A)"]
    B1 --> B2["recipe parts · data/recipes/&lt;interface&gt;.yaml"]
    B2 --> B3["one CircuitTemplate → pins.assign_pins_detailed → circuit.build_circuit(allow_unresolved)"]
    B3 --> B4["rules R01–R13 · BOM · explanation (no firmware / Wokwi)"]
```

- **Decomposition (`decompose.py`).**
  - The LLM picks only from enums built at runtime: the capabilities that some Tier A part provides, and the 3 template ids.
  - The JSON schema goes to vLLM structured output (`response_format: json_schema`).
  - Pydantic validates the reply in both modes, with one retry.
  - Wishes that no capability covers go to `unsupported`, and the response states them plainly.
- **Routing.** Mode A runs when `matches_template` is set and the requested capabilities ⊆ the template's `capabilities:` (in its YAML). Everything else runs Mode B.
- **Roles (`dynamic.py`).** One role per block. A part that also covers later blocks covers them too (one temperature/humidity sensor, not two). Candidates are ranked:
  1. compatible first: the part has a recipe, a recipe rail is inside its supply range, and its signal level suits the controller;
  2. then the most requested capabilities covered;
  3. then the cheapest known price, the most verified specs, and catalogue order.
- **Recipes.** These expand into the same `RoleSpec`/`ConnectionSpec` objects as the project YAMLs, so there is one circuit engine.
  - I2C parts share the nets `SDA`/`SCL`, on the controller's `i2c_sda_pin`/`i2c_scl_pin` specs.
  - PWM uses pin kind `pwm` or the `pwm_pins` spec.
  - If the data is missing, the wire is UNRESOLVED. It is never guessed.
- **Never guessed.**
  - A role with no Tier A part is `NO_TIER_A_MATCH`, with Tier B parts listed as `suggestions`.
  - A wire that the catalogue cannot build is `Connection(unresolved=True, reason=…)`. The rules ignore it, and R13 reports it.
  - Running out of pins of a supported kind is a clear `pin_assignment_failed` (422).
- **Design IR (`models.py`).** `HardwareDesign` (schema_version 1) is attached to every result, Mode A included. Status comes from facts:
  - `NEEDS_HUMAN_REVIEW` (a missing part or an unresolved wire) beats `FAILED` (a rule FAIL);
  - `FAILED` beats `VALIDATED_WITH_WARNINGS` (WARN or UNKNOWN);
  - only all-PASS designs are `COMPLETED` (Mode A, with firmware) or `GENERATION_READY` (Mode B).
- **Tests.** The workbook has no capability data yet, so the Mode B tests and `scripts/generate_dynamic.py` use a fixture overlay (`Backend/tests/modeb_catalogue.py`). Mode A is guarded by byte-for-byte snapshots of `generated_projects/` (`test_template_snapshots.py`).

## NextGen: projects, versions and selective regeneration (`Backend/app/project/`)

- **Storage (`db.py`).**
  - SQLite through SQLAlchemy 2.x, at `DATABASE_URL` (default `sqlite:///data/runtime/protopilot.db`; relative paths are under `Backend/`).
  - `metadata.create_all` runs at startup. There is no Alembic and no auth; every project belongs to one default user.
  - Tables: `projects` (soft delete), `messages`, `project_versions` and `artifacts`.
  - `project_versions` rows are immutable: a SQLAlchemy `before_update` hook raises.
  - Artifact files live in `RUNTIME_DIR/projects/<project_uuid>/<version_uuid>/<type>.<ext>`. Paths are built only from UUIDs and the fixed artifact types, and are checked to stay inside the runtime folder.
- **Artifact chain (`artifacts.py`).** `requirements → design → parts → pin_map → circuit → {checks, bom, wokwi, firmware}`; `explanation ← (requirements, parts, checks)`.
  - `input_hash` = sha256 of the canonical JSON of the artifact's direct inputs plus its generator version.
  - Electrical artifacts also hash a fingerprint of the catalogue and data files.
  - Inputs are what each generator reads. `parts` never sees the project name, and the steps after it see only which part fills which role. So a rename rebuilds nothing electrical, and removing Wi-Fi keeps the BOM.
  - Deterministic steps are recomputed (milliseconds) and compared. A matching hash copies the previous record and shares its file (`reused=true`).
  - The LLM explanation is genuinely skipped when the facts it would see are unchanged.
- **Change by chat (`modify.py`).**
  - Qwen sees the current requirements and a design summary (not the chat) and returns one `ChangeRequest`. The kinds are: `replace_controller`, `add_block`, `remove_block`, `set_wifi`, `set_power`, `set_budget`, `rename`, `set_parameter`, `unclear`.
  - Values are checked against the catalogue. An unclear or impossible change, such as an Uno while Wi-Fi is on, becomes a question and no version is created.
  - Routing runs again on the new requirements. A controller swap keeps a template project in Mode A; a block the template lacks moves it to Mode B.
- **Failures.**
  - A failed generation inserts a version with a FAILED artifact for the failing step. The previous version stays current with its files untouched, and a failed version cannot be restored.
  - If Qwen is down, the API returns `503 llm_unavailable` and stores nothing.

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

## The 13 rules (`rules.py`)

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
| R11 I2C address conflict | devices whose SDA pins share a net have different addresses | FAIL: two devices on one address. UNKNOWN: an address missing (with 2+ devices) | `i2c_address` |
| R12 signal level | a module output wired straight to a controller input (no divider or level shifter between) is within logic level | FAIL: e.g. a 5 V module into 3.3 V logic | `signal_voltage`, else `output_high_v` / `output_max_v`, `logic_voltage` |
| R13 unresolved connections | every wire was built from catalogue pin/interface data | WARN: a wire is marked `unresolved`. The design becomes NEEDS_HUMAN_REVIEW (`rules.design_status`) | `Connection.unresolved` |

Unresolved wires are left out of the netlist, so a guessed wire can never make another rule pass.
R11–R13 are covered in `Backend/tests/test_rules_nextgen.py`.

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
| `capabilities.py` | the controlled capability list (`data/capabilities.yaml`) |
| `design/models.py` | design IR: `HardwareDesign`, roles, blocks, `DesignStatus`, `compute_status`, `Decomposition` |
| `design/recipes.py` | interface recipes (`data/recipes/*.yaml`) → template roles and connections |
| `design/decompose.py` | enum-restricted decomposition, Mode A/B routing, `design_from_chat` |
| `design/dynamic.py` | Mode B pipeline |
| `project/db.py`, `project/service.py`, `project/api.py` | SQLite models, project service (versions, restore, files), `/api/projects` routes |
| `project/artifacts.py` | artifact chain, input hashes, reuse decisions |
| `project/modify.py` | change-by-chat: `ChangeRequest`, validation, `ChangeImpact` |
| `uploads/service.py`, `uploads/api.py`, `uploads/qa.py` | datasheet uploads into the RAG pipeline (reusing `ingest.py`), status tracking, "Ask this datasheet" with untrusted-evidence prompting |
