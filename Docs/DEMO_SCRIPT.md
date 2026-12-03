# ProtoPilot: 5-minute demo script

## Before the demo (10 min earlier)

- [ ] vLLM running on the HPC and the tunnel open: `ssh -N -L 8000:<compute-node>:<vllm-port> <user>@<login-node>`
- [ ] Qdrant running: `docker start qdrant`
- [ ] API: `.venv/bin/uvicorn Backend.app.main:app --port 8002`
- [ ] Frontend: `cd Frontend && npm run dev`, then open http://localhost:5173. **The header dot is green ("AI: live").**
- [ ] Do one warm-up irrigation request so the model and embedder are loaded and the demo request is fast.
- [ ] Have a Wokwi tab ready (https://wokwi.com/projects/new/esp32) and a terminal at the project root.
- [ ] Backup plan: if the HPC is down, restart the API with `LLM_MODE=mock`. Every step below still works,
      except that the chat always produces the irrigation project.

---

## 1 · Irrigation with Wi-Fi (≈2 min)

**Type:** `I travel a lot and my balcony plants dry out. Water them automatically and let me check on my phone.`

- **Questions (≈20 s).** If the assistant asks follow-ups (at most 3), answer: `ESP32, USB power, budget 1500 rupees`.
  *Say:* "The LLM only turns my words into a small JSON of requirements, and it asks when something is missing.
  It never picks parts or pins."
  *(If it doesn't ask, it already had enough. The questions path is covered by `test_api_from_chat_returns_questions`.)*
- **Parts & BOM (≈30 s).** Point at a card's reason and **hover a "datasheet p.N" chip** to show the real snippet
  from the ingested PDF.
  *Say:* "Every spec comes from our curated catalogue with its datasheet page. Unknown values stay blank, and
  prices aren't filled in yet, so the BOM total is honestly marked *partial*."
- **Checks: R07 (≈20 s).** Open *Checks* and find `R07_adc_pin … GPIO32: ADC-capable`.
  *Say:* "On an ESP32, ADC2 pins stop working while Wi-Fi is on. The pin assigner skips ADC2 when Wi-Fi is
  needed, so the sensor lands on GPIO32, an ADC1 pin, and rule R07 checks it again. Many checks say UNKNOWN
  because a spec is missing. A rule never reports PASS without data."
  Point at the banner: *"Checks are automated and limited."*
- **Wiring (≈10 s).** Show the React Flow diagram (red power, black ground, blue signals) and the table below it.
- **Wokwi (≈40 s).** Open *Code*, click **Copy**, paste into Wokwi's `sketch.ino`. Click **Copy diagram.json**
  and paste it into the `diagram.json` tab. Press ▶.
  - Tip: in the sketch, set `WIFI_SSID` to `"Wokwi-GUEST"` and the password to `""` so Wi-Fi connects at once.
    Otherwise it gives up after 15 s and keeps watering offline.
  - **Turn the potentiometer right (the "dry" end).** The red LED, standing in for the pump, lights. Turn it left
    (wet) and the LED goes off. The Serial Monitor prints `moisture=… pump=ON/OFF`.
  - If the pot stays dry for 10 s, the pump stops and rests for 60 s. That is the safety limit, not a bug.
  - *Say:* "The simulation notes list every substitute: a pot for the sensor, an LED for the pump. The MOSFET,
    diode and supply aren't simulated. This tests the firmware logic, not the real hardware."

## 2 · "Use what I have" (≈1 min)

- Switch the header toggle to **Use what I have**. Tick **ESP32 DevKit V1** and **HC-SR501 PIR sensor**.
  Click **What can I build?**
- **Motion-activated light** comes first: 2 parts missing (LED, 220 Ω resistor), shown with the cheapest catalogue
  options and the extra cost. Ticking LED and 220 Ω changes the card to "You have everything".
  *Say:* "This is pure Python, no LLM. It checks which template roles the owned parts fill, and it follows
  the board: with an Uno, the water level alarm doesn't need the echo divider."
- Click **Build this**. All four tabs fill in for the motion light: GPIO4 (PIR) and GPIO13 (LED).

## 3 · A FAIL (≈1 min)

ProtoPilot's templates always put a MOSFET between a GPIO and the pump, so the app never generates the unsafe
version. Asking for "an Arduino Uno driving the pump directly" still gets a MOSFET in the design.
*Say that.* Then show the rule engine on hand-wired bad circuits in the terminal:

```bash
.venv/bin/python scripts/demo_fail.py
```

```
== Arduino Uno drives the pump directly from D7 (wifi=False)
  FAIL R03_gpio_current: M1 on U1.D7: a pump must never be driven directly by a GPIO  → fix: add a MOSFET/transistor driver
  WARN R05_flyback: M1 (pump) has no flyback diode  → fix: add a 1N4007 across the load, cathode (band) to +
== ESP32 with Wi-Fi reads the soil sensor on GPIO4 (ADC2) (wifi=True)
  FAIL R07_adc_pin: S1.AOUT → U1.GPIO4: GPIO4 is ADC2, which does not work while Wi-Fi is on  → fix: move it to an ADC1 pin (GPIO32–39)
```

Optional: `.venv/bin/python -m pytest Backend/tests/test_rules.py -q` runs all 10 rules' FAIL/WARN/UNKNOWN cases.

## 4 · Mock-mode fallback (≈30 s)

- **The LLM goes away:** stop the SSH tunnel (Ctrl-C) and reload the page. The dot turns **red** with the reason.
  Send a chat message: it shows *"Could not understand the request right now"* with a **Retry** button, and no
  made-up result appears.
- **The pipeline still works without it:** *Use what I have → Build this* still generates the full project. Only
  the explanation falls back to a deterministic template built from the same facts.
- **Offline mode:** restart the API with `LLM_MODE=mock .venv/bin/uvicorn Backend.app.main:app --port 8002`.
  The dot turns **grey ("AI: mock mode")** and every LLM call returns a fixture. This is how all ~290 backend tests
  run without the HPC (`.venv/bin/python -m pytest -q`).

**Closing line:** "The LLM understands and explains. Everything that could damage hardware is decided by code we
can test."
