# ProtoPilot NextGen: demo script (≈8 min)

Flow: irrigation template → plant monitor (dynamic) → swap to an Uno (it asks about Wi-Fi first) → remove Wi-Fi (v2) → Uno (v3) → restore v1 (v4) → reload the page → versions.

## Before the demo (10 min earlier)

The real catalogue has **no capability data yet** (0 of 20 parts), so the dynamic plant monitor needs the **demo overlay**. The overlay is `Backend/tests/fixtures/modeb_overlay.json`: test parts and capabilities on top of `components.json`. While it's on, the app shows an amber "Demo catalogue" banner.

**Option A: offline (recommended, verified end to end)**

```bash
# terminal 1, project root (a separate demo database keeps your real projects untouched)
LLM_MODE=mock CATALOGUE_OVERLAY=tests/fixtures/modeb_overlay.json \
DATABASE_URL=sqlite:///data/runtime/demo.db RUNTIME_DIR=data/runtime/demo \
.venv/bin/uvicorn Backend.app.main:app --port 8002
# terminal 2
cd Frontend && npm run dev        # http://localhost:5173
```

- [ ] The header says **"AI: mock mode"** (grey dot), and the amber demo-catalogue banner is visible.
- [ ] In mock mode the reply is picked by **keywords** in your message (`Backend/app/project/mock_routing.py`). **Type the phrases below exactly** (or click the example and follow-up buttons, which use the same phrases).
- [ ] To start clean, delete `Backend/data/runtime/demo.db` and the folder `Backend/data/runtime/demo/` (your real projects live elsewhere and are untouched).

**Option B: live Qwen**
- Open the SSH tunnel to vLLM, then start the API with `LLM_MODE=live` (plus `CATALOGUE_OVERLAY=…` for step 2). The header dot should be green.
- Step 1 works on the real catalogue.
- Step 2 needs the overlay until the workbook has capability columns. Without it, Qwen can only list the plant-monitor wishes as *unsupported*.
- The decomposition and change prompts have only been tested with mock fixtures in this iteration. Do a full rehearsal live before showing it.

---

## 1 · Irrigation: a verified template (≈1.5 min)

**Type:** `Water my balcony plant automatically when the soil is dry, with Wi-Fi.`

- **Sidebar:** a new project, "Automatic plant watering", with a **Template** badge and **v1**. The URL now ends in `?project=<id>`.
- **Parts & BOM:** the explanation at the top. Each card has an **A · verified** tier badge, a category path ("Microcontroller board"…) and its reason.
  - *Say:* "Specs come from the catalogue with their datasheet source. Unknown prices keep the BOM total marked *partial*."
- **Checks:** `R07_adc_pin … GPIO32: ADC-capable`.
  - *Say:* "ADC2 doesn't work while Wi-Fi is on, so the pin assigner used an ADC1 pin. Rules say UNKNOWN when a spec is missing, never PASS."
- **Code:** the generated sketch plus the Wokwi box. Optional: paste it into Wokwi as in the original demo. Set `WIFI_SSID` to `"Wokwi-GUEST"`, then turn the potentiometer to "dry".
- **Architecture:** status banner *VALIDATED WITH WARNINGS · Template*, with blocks → roles → parts.

## 2 · Plant monitor: a dynamic design (≈1.5 min)

Click **+ New project**, then **type:** `Monitor my plant: soil moisture, temperature, humidity and light level over Wi-Fi.`

- **Sidebar:** "Plant monitor", with a **Dynamic** badge.
- **Architecture:** 5 functional blocks → 4 roles → 4 parts.
  - *Say:* "No template covers this. The model only picked capabilities from a list the catalogue supports. The code chose the parts. One temperature/humidity sensor covers two blocks, and Wi-Fi is a controller feature."
- **Wiring:** both I2C modules share SDA/SCL (GPIO21/22), and the soil sensor is on GPIO32 (ADC1).
- **Checks:** R11 says the two I2C addresses differ, and there is no FAIL.
- **Code:** *"No firmware for this design"*: firmware and Wokwi are only generated for verified templates.
  - *Say:* "We'd rather give no code than unverified code."

## 3 · Change by chat (≈2 min)

1. **Type:** `Use an Arduino Uno instead`. ProtoPilot **asks** "No arduino_uno in the catalogue has Wi-Fi. Should I turn Wi-Fi off first?" (amber bubble). **No version is created.**
   - *Say:* "It never silently drops a requirement."
2. **Type:** `Remove Wi-Fi`. **v2.** The impact card shows *set wifi → off*, the changed requirements (blocks, wifi), and the artifacts:
   - rebuilt, in amber: everything else, because the Wi-Fi flag feeds parts, pins, circuit, checks and firmware;
   - reused, in grey: **bom**, because the same parts fill the same roles.
3. **Type:** `Use an Arduino Uno instead`. **v3.** The card shows `controller: esp32_devkit_v1 → arduino_uno_r3`, the rebuilt pin map, circuit, checks and BOM, and *No new warnings or failures*.
   - *Say:* "Each artifact has an input hash. Only what changed is rebuilt, and the explanation reuses the stored text when its facts are unchanged."

## 4 · Versions, restore, reload (≈1.5 min)

- **Versions tab:** a timeline v3 (current) · v2 · v1, with summaries and timestamps.
- On **v1**, click **View**. An amber banner shows *"Viewing version 1 (read-only)"*. Every tab shows v1 (ESP32 + Wi-Fi), and the chat is disabled.
- Click **Restore** in the banner. **v4** "Restored version 1" becomes current. v2 and v3 are still listed, because restore never deletes.
- **Reload the browser (⌘R).** The same project reopens from the URL with v4, and the chat history comes back from the database.
  - *Say:* "Projects, messages, versions and every artifact are in SQLite plus files on disk. Versions are immutable."
- Optional: in the sidebar's **…** menu, **Rename** the project, or **Delete** it (a soft delete: hidden but kept).

## 5 · Optional extras

- **Use what I have:** the header toggle → tick *ESP32 DevKit V1* + *HC-SR501 PIR sensor* → **What can I build?** → **Build this**. The result is not saved; a banner says so.
- **A FAIL on hand-wired circuits:** run `.venv/bin/python scripts/demo_fail.py`. It shows the R03 pump-on-GPIO and R07 ADC2-with-Wi-Fi FAILs.
- **LLM down:** stop the tunnel (live mode) and send a message. You get *"The AI service is unavailable right now. Nothing was changed"*, with **Retry**, and no version is created.

**Closing line:** "The LLM only picks from lists we give it and explains. Parts, pins, wires and safety checks are code we can test. Anything the catalogue can't back up is flagged, not guessed."
