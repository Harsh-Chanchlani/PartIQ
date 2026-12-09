"""
List the models your backup LLM key can use, to choose LLM_FALLBACK_MODEL (Docs/LLM_FALLBACK.md).

    python scripts/list_fallback_models.py            # every model id of LLM_FALLBACK_PROVIDER
    python scripts/list_fallback_models.py fast       # only ids containing "fast"

Reads LLM_FALLBACK_PROVIDER and its key (NVIDIA_API_KEY, XAI_API_KEY or GROQ_API_KEY) from Backend/.env (or the
environment). Never prints the key or the base URL.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Backend.app.config import get_settings  # noqa: E402


def main() -> int:
    settings = get_settings()
    label, key_name = settings.fallback_label, settings.fallback_preset["key_fields"][0].upper()
    if not settings.fallback_api_key:
        print(f"{key_name} is not set (Backend/.env); LLM_FALLBACK_PROVIDER={settings.llm_fallback_provider}.")
        return 1
    from openai import OpenAI

    client = OpenAI(base_url=settings.fallback_base_url, api_key=settings.fallback_api_key, timeout=20, max_retries=0)
    try:
        ids = sorted(m.id.removeprefix("models/") for m in client.models.list())
    except Exception as exc:  # the error text could echo request details: print only its type
        print(f"Could not list {label} models ({type(exc).__name__}). Check {key_name} and your network.")
        return 1
    wanted = (sys.argv[1] if len(sys.argv) > 1 else "").lower()
    shown = [i for i in ids if wanted in i.lower()]
    for model_id in shown:
        mark = "  <- in use" if model_id == settings.fallback_model else ""
        print(f"{model_id}{mark}")
    print(f"\n{len(shown)} {label} model(s). In use: {settings.fallback_model}. "
          "Pick a fast one and set LLM_FALLBACK_MODEL=<id> in Backend/.env.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
