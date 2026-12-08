# vLLM launch settings for the design agent (Qwen3-32B)

The design agent (`Backend/app/design/agent.py`) makes several calls per request: thinking calls
with a large catalogue table in the prompt, and structured (JSON-schema) calls. The defaults most
HPC jobs use (4096-token context, no reasoning parser) truncate those prompts and leak `<think>`
text into replies. Apply these flags on the HPC side; the backend adapts to whatever it finds
(see "What the backend checks" below).

## Recommended command

```bash
vllm serve Qwen/Qwen3-32B \
  --served-model-name Qwen3-32B \
  --max-model-len 32768 \
  --reasoning-parser qwen3 \
  --enable-auto-tool-choice --tool-call-parser hermes \
  --generation-config auto \
  --enable-prefix-caching \
  --gpu-memory-utilization 0.90 \
  --port 8000 --api-key "$VLLM_API_KEY"
```

| Flag | Why |
|---|---|
| `--max-model-len 32768` (minimum **16384**) | One agent step sends the catalogue table (up to ~6k tokens) plus the plan, and thinking needs room for up to ~4k tokens of reasoning. 4096 is far too small. If memory is tight, use 16384 and keep `AGENT_THINK_MAX_TOKENS` at 1536. |
| `--reasoning-parser qwen3` | Puts Qwen3's thinking into `message.reasoning_content` instead of the answer. **The name depends on the vLLM version**: `qwen3` on vLLM ≥ 0.9; on 0.8.x use `--enable-reasoning --reasoning-parser deepseek_r1`. Run `vllm serve --help \| grep -A3 reasoning-parser` on the HPC to see which names your version accepts. |
| `--enable-auto-tool-choice --tool-call-parser hermes` | Qwen3 uses the Hermes tool-call format. With it, the agent's lookups (`get_part`, `search_parts`, `ask_datasheet`) use native tool calls; without it the backend falls back to a JSON action protocol (slower: one extra round trip per lookup and no guided parsing). |
| `--generation-config auto` | Uses Qwen3's own sampling defaults when a request does not set them. |
| `--enable-prefix-caching` | The catalogue table and system prompts repeat across calls, so caching them cuts latency noticeably. |

Structured output uses vLLM's guided decoding (`response_format: {"type": "json_schema"}`).
It is on by default (`--guided-decoding-backend auto`/`xgrammar`); no flag is needed.

## Qwen3 sampling (set per request by the backend)

| Call | enable_thinking | temperature | top_p | top_k | max_tokens |
|---|---|---|---|---|---|
| `think()` | true | 0.6 | 0.95 | 20 | 4096 (agent steps: `AGENT_THINK_MAX_TOKENS`, default 1536) |
| `structured()` | false | 0.2 | default | default | `LLM_STRUCTURED_MAX_TOKENS` (2048) |
| explanations, replies (`chat_text`) | false | 0.2 | default | default | default |

Qwen's own guidance: do not use greedy decoding (temperature 0) with thinking on, since it can loop.
Thinking is kept off for JSON calls, so guided decoding never has to constrain a `<think>` block.

## What the backend checks at startup

In live mode, `LLMClient.probe()` runs once in the background at API start and logs a line like

```
LLM capabilities: {'json_schema': True, 'tool_calls': True, 'reasoning_content': True, 'max_model_len': 32768, 'probed': True}
```

`GET /api/ai/health` shows the same dictionary under `capabilities` (never the URL or key).
Fallbacks:

* `json_schema: False`: structured calls use `{"type": "json_object"}` and rely on Pydantic validation plus one retry.
* `reasoning_content: False`: the reasoning is cut out of `<think>…</think>` in the content instead.
* `tool_calls: False` (or not probed yet): lookups use the JSON action protocol (`{"action": "get_part", "args": {…}}` … `{"action": "final", …}`).
* `max_model_len < 16384`: a warning is logged; long agent prompts may be truncated or rejected.

## Backend settings (Backend/.env)

```
LLM_TIMEOUT_SECONDS=120
AGENT_BUDGET_SECONDS=120       # wall clock for one design-agent run / chat message (incl. lookups)
AGENT_THINK_MAX_TOKENS=1536    # per thinking step inside the agent
AGENT_MAX_REVISIONS=2          # rule-check revision rounds
DESIGN_AGENT=true              # false = the earlier decomposition flow for new projects
AGENT_TOOL_CALLS_PER_STEP=15   # lookups (get_part / search_parts / ask_datasheet) per agent step
AGENT_TOOL_CALLS_PER_TURN=40   # lookups per chat message
AGENT_TOOL_RESULT_CHARS=12000  # per tool result (~3000 tokens)
AGENT_PASSAGE_CHARS=1200       # per datasheet passage
AGENT_DATASHEET_TIMEOUT_SECONDS=30
AGENT_STRICT_TRUST=false       # true = exact-page citations only, conflicts force "needs review"
PRELOAD_RETRIEVAL=true         # load BGE-M3 / Qdrant / reranker at API start
```

With the relaxed lookup limits a single prompt can carry several large tool results, so 32768 tokens of context
is strongly recommended (16384 works only with lower `AGENT_TOOL_RESULT_CALLS`/`_CHARS`).
