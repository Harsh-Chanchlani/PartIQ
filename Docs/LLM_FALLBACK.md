# LLM fallback: HPC Qwen first, then a backup (NVIDIA, Grok or Groq)

Every LLM call (design agent incl. lookups, intent, change-by-chat, replies, explanations, datasheet Q&A and the
older PartIQ RAG) goes through one client, `Backend/app/llm.py`:

1. It tries the **primary**: Qwen3-32B on the HPC vLLM server (SSH tunnel).
2. If the primary is **unreachable, times out, returns HTTP 5xx or does not serve the model (404)**, the same
   request goes to the **backup**, chosen with `LLM_FALLBACK_PROVIDER`:
   * `nvidia`: NVIDIA API catalog (build.nvidia.com; Kimi, Nemotron and other hosted models)
   * `grok`: xAI Grok (api.x.ai)
   * `groq`: Groq (fast inference; keys start with `gsk_`. Not the same as Grok, whose keys start with `xai-`)
3. After a primary failure the primary is skipped for `LLM_PRIMARY_RETRY_AFTER_S` (60 s), then tried again
   automatically. When it answers again, requests return to it.

Errors that are our own request bugs (HTTP 400/401/403/422 from the primary) do **not** fail over. Invalid JSON
gets one repair retry on the same provider. `LLM_MODE=mock` (tests) never calls any provider.

The UI shows which model answered: a small badge under each reply (**HPC Qwen3-32B** or **Backup: NVIDIA
&lt;model&gt;**, **Backup: Grok …**, **Backup: Groq …**) and the header dot: green = HPC, amber = backup,
red = neither reachable, grey = mock.

## 1. Get an API key (only for the provider you choose)

| Provider | Where | `.env` name |
|---|---|---|
| `nvidia` | build.nvidia.com → sign in → Get API Key (key starts with `nvapi-`) | `NVIDIA_API_KEY` |
| `grok` | console.x.ai → API Keys → Create API key (needs credits; key starts with `xai-`) | `XAI_API_KEY` (or `GROK_API_KEY`) |
| `groq` | console.groq.com → API Keys → Create API key (key starts with `gsk_`) | `GROQ_API_KEY` |

Put it in `Backend/.env`. Never commit it (`.env` is git-ignored) and never paste it into chat, issues or logs.
`LLM_FALLBACK_API_KEY` overrides the provider's own name if you prefer one name for all.

## 2. Settings (`Backend/.env`)

```ini
LLM_MODE=live

# primary: the older LLM_BASE_URL / LLM_MODEL / LLM_API_KEY / LLM_TIMEOUT_SECONDS names still work
LLM_PRIMARY_BASE_URL=http://127.0.0.1:8000/v1
LLM_PRIMARY_MODEL=Qwen3-32B
LLM_PRIMARY_API_KEY=
LLM_PRIMARY_CONNECT_TIMEOUT_S=4      # a dead tunnel is detected in ~4 s
LLM_PRIMARY_TIMEOUT_S=120
LLM_PRIMARY_RETRY_AFTER_S=60         # circuit breaker cool-down

# backup
LLM_FALLBACK_ENABLED=true
LLM_FALLBACK_PROVIDER=nvidia         # nvidia | grok | groq
NVIDIA_API_KEY=                      # secret: the chosen provider's key
# optional overrides (empty = the provider's preset, see the table below)
# LLM_FALLBACK_BASE_URL=
# LLM_FALLBACK_MODEL=
# LLM_FALLBACK_REASONING_EFFORT_THINK=        # "off" = never send reasoning_effort
# LLM_FALLBACK_REASONING_EFFORT_STRUCTURED=
LLM_FALLBACK_TIMEOUT_S=90
LLM_FALLBACK_MAX_TOKENS=4096
LLM_FALLBACK_DAILY_REQUEST_LIMIT=500
```

Presets (`FALLBACK_PRESETS` in `Backend/app/config.py`):

| Provider | Base URL | Default model | reasoning_effort (think / JSON) |
|---|---|---|---|
| `nvidia` | `https://integrate.api.nvidia.com/v1` | `moonshotai/kimi-k3.1-pro` | `low` / `low` |
| `grok` | `https://api.x.ai/v1` | `grok-4-1-fast-reasoning` | not sent (Grok 4 models reason by themselves and reject it) |
| `groq` | `https://api.groq.com/openai/v1` | `openai/gpt-oss-120b` | `medium` / `low` |

The backup is used only when `LLM_FALLBACK_ENABLED=true` **and** the chosen provider's key is set. Restart the
backend after changing `.env`. To switch provider, change `LLM_FALLBACK_PROVIDER` and set that provider's key;
leave `LLM_FALLBACK_BASE_URL` empty (another provider's URL left there would send the requests to the wrong provider).

## 3. Pick a model

```bash
python scripts/list_fallback_models.py          # every model your key can use (for LLM_FALLBACK_PROVIDER)
python scripts/list_fallback_models.py fast     # only ids containing "fast"
```

The default model ids may be retired by the provider: check with the script and set `LLM_FALLBACK_MODEL=<id>`
if needed. The script never prints the key. Speed matters: one design makes 10–30 calls inside a 120 s budget,
so pick a fast model. NVIDIA on 2026-12-09 (free endpoint): `moonshotai/kimi-k3.1-pro` answered correctly but took
18–40 s per call and often returned 503 "queue max_wait_ms limit reached" (overloaded); the Nemotron models were
faster and handled reasoning, JSON schema and tool calls correctly: `nvidia/nemotron-3.5-super-vl-120b-a12b`
(1–7 s), `nvidia/nemotron-3.5-lightning-30b-a3b` (1–12 s), `nvidia/nemotron-3-ultra-550b-a55b` (3–19 s). Groq on 2026-12-09: `qwen/qwen3-32b` is retired;
`openai/gpt-oss-120b` handled reasoning, JSON schema and tool calls correctly in < 1 s each (`qwen/qwen3.8-27b`
was as fast but got a simple power-supply question wrong). Groq's free tier allows only 8,000 tokens per minute,
too little for one design (about 10,000 tokens per agent step); use its paid Dev tier.

Check it: `GET http://localhost:<backend port>/api/ai/health` shows `fallback.ok: true` (and
`fallback.provider`). Stop the SSH tunnel and the same endpoint shows `active: "fallback"` once a request has
failed over (or immediately if the primary `/models` check fails).

## 4. Privacy

When the backup answers, **the user's messages, the project's design data (plan, parts, catalogue extracts) and
any looked-up datasheet passages are sent to that provider** (NVIDIA, xAI or Groq). Check its current API data
terms before using real or sensitive projects. With `LLM_FALLBACK_ENABLED=false` nothing ever leaves the HPC.

## 5. Cost and limits

* `LLM_FALLBACK_DAILY_REQUEST_LIMIT` (500): every request sent to the backup (incl. retries) is counted per
  provider per UTC day in `Backend/data/runtime/llm_usage.sqlite3`. At the limit the backup stops with a clear
  error until the next UTC day. One design can take 10–30 requests (thinking, lookups, JSON steps, reply).
  Grok is pay-as-you-go (the xAI account needs credits); NVIDIA and Groq have free tiers with rate limits.
* HTTP 429 / `RESOURCE_EXHAUSTED` and HTTP 503 (overloaded): retried after 1 s, 2 s and 4 s, then the request
  fails with "AI service unavailable" (nothing is saved). If 503s persist, pick another `LLM_FALLBACK_MODEL`.
* `LLM_FALLBACK_MAX_TOKENS` (4096) is the minimum `max_tokens` sent to the backup: reasoning tokens count against
  this limit, so the smaller limits used for Qwen would cut replies off. If backup replies come back empty or
  truncated, raise it.
* If the chosen model rejects `reasoning_effort`, it is dropped automatically (logged once).

## 6. Turn it off

`LLM_FALLBACK_ENABLED=false` → only the HPC model is used; if it is down, the app shows "The AI service is
unavailable right now" and creates no version (deterministic features such as the catalogue still work).

## How requests are translated for the backup

* vLLM-only options are removed: `extra_body` (`chat_template_kwargs`, `top_k`) and any `guided_*`.
* The same system prompts as for Qwen, plus one line: "Return only the requested output; no preamble."
* JSON steps: `response_format: json_schema` with the Pydantic schema **inlined** (no `$ref`/`$defs`, recursion
  cut). If the provider rejects the schema, it is retried without the keywords it may not support (logged), then
  with `json_object` and the schema in the prompt. Every reply is validated with Pydantic either way.
* Lookup tools (`get_part`, `search_parts`, `ask_datasheet`): native OpenAI-style `tools`. The assistant message
  is sent back exactly as the provider returned it (all its fields). If native tools are
  refused, the step restarts with the JSON action protocol. One agent step never switches provider halfway.
* `<think>…</think>` blocks are stripped from every provider's output.

## Logs

Switches are logged without prompts or keys, e.g.

```
LLM: HPC primary unavailable (APIConnectionError); using the NVIDIA backup (moonshotai/kimi-…), retrying the primary in 60 s
LLM: HPC primary is answering again; back from the NVIDIA backup
```

## Manual check

1. Backend running with the tunnel up: send a message; the badge reads **HPC Qwen3-32B** and the dot is green.
2. Stop the SSH tunnel. Send "make a bird scarer that runs on battery". The reply arrives with the amber
   **Backup: NVIDIA …** badge, the dot turns amber, and "How I decided" still lists the lookups.
3. Restart the tunnel, wait 60 s, send another message: the **HPC** badge and the green dot return.
