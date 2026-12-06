# ProtoPilot NextGen: iteration report

Branch `nextgen`. The audit at the start is in [NEXTGEN_AUDIT.md](NEXTGEN_AUDIT.md), and the design in [ARCHITECTURE.md](ARCHITECTURE.md).
This report describes only behaviour that runs and is covered by tests, or that was checked in the browser. Section 5 lists what does not work yet.

## 1. What was built

### Catalogue foundation
- **Optional workbook columns.** The converter (`Backend/scripts/sheet_to_catalogue.py`) accepts 9 optional parts-tab columns:
  - `subcategory`, `family_id`, `form_factor`, `tier` (A/B/C, default A), `capabilities`, `interface`, `datasheet_url`, `i2c_address`, `signal_voltage`.
  - Each is validated, and capabilities must be in `Backend/data/capabilities.yaml` (17 ids).
  - If any row has an error, nothing is written.
  - The old workbook still converts **byte-for-byte as before**: a regression test checks it against a frozen copy.
- **Catalogue API:**
  - `catalogue.by_capability(cap, tier="A")`, `search(text)` and `tree()`;
  - `GET /api/components/tree` and `GET /api/components/search?q=`, with Tier B parts flagged `partial_data`.
- **Tier A only in selection.** The selector only auto-selects Tier A parts.
- **New rules:**
  - **R11:** I2C address conflict on a shared bus.
  - **R12:** module signal level above the controller's logic, with no divider or shifter in between.
  - **R13:** unresolved connections, which make the design NEEDS_HUMAN_REVIEW.
  - Unresolved wires are left out of the netlist, so a guessed wire can never make another rule pass.

### Design IR and Mode B
- **Design IR** (`Backend/app/design/models.py`): `HardwareDesign` (schema v1) with blocks, roles, connections, pin map, unsupported requirements and a `DesignStatus`.
  - The status comes from facts in this order: review > FAILED > warnings > ready/completed.
  - Every result carries a design, template ones included.
- **Interface recipes:** 9 files in `Backend/data/recipes/`:
  - analog/digital sensor, digital output, LED, I2C, 1-Wire, ultrasonic, servo, switched load.
  - They expand into the same template objects that `circuit.py` already resolves, so there is one circuit engine.
  - `pins.py` gained PWM and I2C needs. These come only from catalogue data (`pwm_pins`, `i2c_sda_pin`/`i2c_scl_pin`); without it, the wire is UNRESOLVED.
- **Decomposition** (`decompose.py`):
  - Qwen picks capabilities from an enum built at run time (what Tier A parts offer) and passes the JSON schema to vLLM structured output. It is validated in both modes, with one retry.
  - Anything uncovered goes to `unsupported`.
  - **Routing:** a template is used (Mode A, unchanged) when it covers every requested capability. Otherwise the design goes to Mode B (`dynamic.py`).
- **Mode B behaviour:**
  - Role ranking: compatible parts first, then the most requested capabilities covered, then the cheapest, then the most verified specs.
  - A role with no Tier A part is `NO_TIER_A_MATCH`, with Tier B parts as suggestions.
  - Running out of ADC pins gives a clear 422 error.
  - No firmware or Wokwi (`firmware_note`).
- **Mode A is protected:** byte-identical snapshots of `generated_projects/` (sketch, README, diagram, BOM, checks, explanation and every pre-existing `result.json` field).
- **Saved example:** `generated_projects/plant_monitor_dynamic/`, generated from the fixture catalogue and labelled as such.

### Persistence, versions, selective regeneration
- **Storage:** SQLite via SQLAlchemy 2.x (`DATABASE_URL`, tables created at startup, one default user).
  - Tables: `projects` (soft delete), `messages`, `project_versions` and `artifacts`.
  - Version rows are immutable: an UPDATE raises.
  - Artifact files live at `runtime/projects/<uuid>/<uuid>/<type>.<ext>`, with paths checked to stay inside.
- **Artifact chain:** `requirements → design → parts → pin_map → circuit → {checks, bom, wokwi, firmware}`, plus `explanation`.
  - Each artifact's input hash covers what its generator reads, plus a fingerprint of the catalogue and data files.
  - A matching hash reuses the previous record and file.
  - Measured results:
    - a rename rebuilds nothing electrical;
    - a firmware-parameter change rebuilds only the firmware;
    - removing Wi-Fi keeps the BOM;
    - a controller swap rebuilds the pin map, circuit, checks, firmware, Wokwi and BOM.
- **Change by chat** (`modify.py`):
  - Qwen sees only the stored requirements and a design summary, and returns one of 9 change kinds.
  - Values are checked against the catalogue.
  - An unclear or impossible change (e.g. an Uno while Wi-Fi is on) becomes a question, with no version created.
  - A successful change returns a `ChangeImpact` (requirements changed, component swaps, rebuilt/reused artifacts, new warnings/failures).
- **API:** `/api/projects` (create, list, get, PATCH rename, DELETE soft), `…/messages`, `…/versions`, `…/versions/{id}/restore` (always a new version) and `/api/artifacts/{id}/download`.
  - If Qwen is down: `503 llm_unavailable`, and nothing is stored.
  - A failed regeneration is recorded as a FAILED version, while the previous version stays current with its files untouched.

### Frontend
- **Sidebar:** projects with Template/Dynamic badge, current version and last-updated time; "…" menu to rename or delete. The selected project is in the URL (`?project=`), so a reload reopens it.
- **Project-aware chat:** creates projects, sends changes, loads history from the API, and renders a compact **ChangeImpact card** (requested change, requirements, component swaps, rebuilt vs reused, new warnings/failures). Questions show in amber.
- **New tab "Architecture":** a React Flow graph of blocks → roles → parts. Unmatched roles are amber, with Tier B suggestions. A banner shows the design status and unsupported requests.
- **New tab "Versions":** a timeline with a status per version. **View** loads a version read-only into every tab, with a *"Viewing version N"* banner and Restore. **Restore** creates a new version.
- **Code tab:** dynamic designs show the firmware note instead of code, and the Wokwi box likewise.
- **Parts tab:** tier badge (A verified / B partial data) and the category › subcategory › family path. The explanation moved here from the chat.
- **Wiring tab:** unresolved wires are dashed amber, with the reason.
- **Unchanged:** the Parts/BOM, Wiring, Checks and Code tabs, and the "Use what I have" view (its results are unsaved and labelled so).

### Demo support (added in this step)
- **`CATALOGUE_OVERLAY`:** opt-in and off by default. It applies the test overlay on top of the real catalogue, and the UI shows a "Demo catalogue" banner while it is on.
- **Mock-mode keyword routing** (`project/mock_routing.py`): picks the fixture from words in the message, so the whole demo runs offline. It has no effect in live mode.
- **Fixed in this step:** SQLite dropped time zones, so the UI showed times 5.5 h off. Timestamps are now stored as UTC and read back time-zone-aware.

## 2. Test results

| Stage | Full suite (`LLM_MODE=mock pytest` from the repo root) |
|---|---|
| Before NextGen | 293 passed |
| After catalogue + rules | 343 passed |
| After design IR + Mode B | 430 passed |
| After persistence + change by chat | 478 passed |
| **Final (with frontend support)** | **498 passed**, 0 failed |

- **Frontend:** `npm run build` (`tsc -b && vite build`) is clean, with no type errors.
- **Browser check** (headless Chrome via Playwright, run by hand, not committed). Setup: offline, with mock LLM and the demo overlay. The whole demo flow passed with **no console errors**:
  - irrigation creates a Template v1;
  - the plant monitor is Dynamic, with the architecture graph and the firmware note;
  - "Uno" asks about Wi-Fi first;
  - remove Wi-Fi → v2, Uno → v3;
  - view v1 read-only → restore → v4;
  - reload reopens the project;
  - rename and delete from the menu;
  - "Use what I have" still works.
- The NEEDS_HUMAN_REVIEW rendering (amber role, Tier B suggestion, unresolved wire) was checked by injecting such a design into an API response, because no demo fixture produces one.

## 3. Simulated vs physically tested

Nothing new was built physically. Mode A firmware and Wokwi are as before. Mode B produces no firmware.

## 4. Deferred (not built)

- **Firmware and Wokwi for Mode B.** Dynamic designs return `firmware = {}` with a note.
- **Auth / multiple users.** Everything belongs to one default user.
- **PostgreSQL and Alembic migrations.** SQLite with `create_all` only.
- **Full dependency-graph tables.** The artifact chain is a fixed list in code (`artifacts.py`), not stored as a graph. Deterministic steps are recomputed and compared; only the LLM explanation is genuinely skipped on reuse.
- **Catalogue to 80+ parts.** The ~47-part tiered catalogue planned for this iteration was **not reached**. `components.json` still has the original 20 parts, with no capability or interface data, because the workbook has not been extended yet. The converter, schema and tests are ready for it.
- **Not built either, as planned:** background queues, PCB, enclosures, supplier APIs, hybrid sparse search.

## 5. Known limitations

1. **Mode B needs catalogue data that doesn't exist yet.**
   - With the real catalogue, no capability is on offer.
   - Live Qwen can only report wishes as unsupported.
   - In mock mode, creating a dynamic project fails with 503 (the fixture's capabilities aren't allowed).
   - The dynamic demo, the Mode B tests and `generated_projects/plant_monitor_dynamic/` all use test fixture parts.
2. **Live LLM not exercised for the new prompts.**
   - The decomposition and change prompts and the `json_schema` structured output were tested with mocks and a fake client only.
   - Qwen's real answers to them are unverified.
3. **Mock mode is keyword-driven.** Messages that miss the keywords get a default fixture (plant monitor, or "unclear" for changes).
4. **Recipes assume standard pin names** (VCC/GND/AOUT/OUT/SDA/SCL/DQ…). A part with other names gets UNRESOLVED wires; nothing maps them automatically.
5. **I2C and PWM need controller specs the workbook doesn't have yet:** `i2c_sda_pin`, `i2c_scl_pin` and `pwm_pins`. The 1-Wire recipe also needs a `res_4k7` part.
6. **Mode A → Mode B role names change.** When a template project switches to dynamic (e.g. after adding a sensor), role names change, so the impact card lists those parts as removed and re-added.
7. **Failed regenerations stay in the history.** They appear as numbered FAILED versions (never current, not restorable).
8. **Renames are split.** PATCH renames are metadata only (no version). A restore doesn't change the project name.
9. **"A · verified" means Tier A** (complete catalogue data). Individual specs can still be unverified, and are marked with `*`.
10. **"Use what I have" is not tier-filtered,** and its results are not saved as projects.
11. **No automated frontend tests.** The UI was checked with the hand-run browser script. The layout targets desktop widths only.
12. **Two tests will break when the workbook grows:** `test_catalogue.py`/`test_schemas.py` assert exactly 20 components, and `test_catalogue_status_on_the_real_catalogue` asserts 0 with capabilities.
13. **SQLite, one process.** A unique constraint guards version numbers, but concurrent edits to one project are not otherwise coordinated.
