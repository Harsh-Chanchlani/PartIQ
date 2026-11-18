"""
Thin client for any OpenAI-compatible chat endpoint.

  Laptop : Ollama        → LLM_BASE_URL=http://localhost:11434/v1
  HPC    : vLLM          → LLM_BASE_URL=http://localhost:8001/v1 (via SSH tunnel)
  Other  : LM Studio, llama.cpp server, hosted APIs …

The RAG code only talks to `LLMClient.chat` / `LLMClient.chat_json`, so the
model and where it runs can change without touching the pipeline.
"""

import json
import re

from openai import OpenAI

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


def _strip_reasoning(text: str) -> str:
    """Reasoning models (e.g. Qwen3) may emit <think>…</think> before the answer."""
    return _THINK.sub("", text or "").strip()


class LLMClient:
    def __init__(self, base_url: str, model: str, api_key: str = "not-needed", temperature: float = 0.0, max_tokens: int = 1200, timeout: float = 180):
        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens

    def chat(self, messages: list[dict], json_mode: bool = False, max_tokens: int | None = None) -> str:
        kwargs = {}
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
            max_tokens=max_tokens or self.max_tokens,
            **kwargs,
        )
        return _strip_reasoning(response.choices[0].message.content)

    def chat_json(self, messages: list[dict], max_tokens: int | None = None) -> dict | None:
        """Ask for a JSON object. Returns None if the model doesn't produce valid JSON."""
        raw = self.chat(messages, json_mode=True, max_tokens=max_tokens)
        return parse_json_object(raw)

    def ping(self) -> bool:
        try:
            self.client.models.list()
            return True
        except Exception:
            return False


def parse_json_object(raw: str) -> dict | None:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)  # tolerate fenced output
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            value = json.loads(raw[start:end + 1])
        except json.JSONDecodeError:
            return None
    return value if isinstance(value, dict) else None
