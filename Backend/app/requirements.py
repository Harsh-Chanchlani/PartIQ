"""
Step 1 of the pipeline: plain-English request → `Requirements`.

The LLM only classifies and extracts. The rules below are then re-applied in
Python so a misbehaving model cannot break them: question cap, "you decide"
handling and the controller default.
"""

import json
import re

from Backend.app.llm import LLMClient, get_llm
from Backend.app.schemas import Requirements

MAX_QUESTIONS = 3
MAX_HISTORY_TURNS = 10  # keep the prompt inside Qwen's 4096-token window
DEFAULT_FIXTURE = "requirements_irrigation"

_YOU_DECIDE = re.compile(
    r"\b(you decide|you choose|you pick|up to you|your call|whatever you (think|suggest|recommend)|"
    r"any(thing)? is fine|don'?t care|no preference|use defaults?|surprise me)\b",
    re.IGNORECASE,
)

SYSTEM_PROMPT = f"""You turn a student's description of a small low-voltage DC electronics project into structured requirements.

Supported project types (project_type):
- "irrigation": soil-moisture sensor switches a small water pump to water plants automatically.
- "water_level_alarm": float switch or ultrasonic sensor detects a tank level and sounds a buzzer / lights an LED.
- "motion_light": PIR motion sensor turns an LED or light on when someone moves nearby.

Rules:
1. Always choose one of the three types. If the request is something else, set project_type to the closest type and add "unsupported request" to notes, with one short note on what was asked.
2. controller: "esp32" or "arduino_uno" if the user states a preference. Otherwise "esp32" when wifi is true, else null.
3. wifi: true only if the user wants phone/app/internet/notifications/remote control.
4. power: "usb", "battery" or "adapter" if stated, else null. budget_inr: integer rupees if stated, else null.
5. notes: short facts from the user that matter for the design (e.g. "two plants", "12 V pump already owned").
6. missing_questions: at most {MAX_QUESTIONS} questions, ONLY about facts that change the design: wifi, power source, controller preference, budget. Never ask about anything already answered in the conversation. If the user says "you decide" or similar, choose sensible defaults and leave missing_questions empty.
7. Never invent component specifications, pins or prices.

Output ONLY one JSON object, no prose, matching this JSON schema:
{json.dumps(Requirements.model_json_schema())}"""


def wants_defaults(text: str) -> bool:
    """True if the user handed the decisions to us ("you decide", "up to you", …)."""
    return bool(_YOU_DECIDE.search(text or ""))


def format_history(history: list[dict]) -> str:
    """Render the last turns as `USER: …` / `ASSISTANT: …` lines (unknown roles are dropped)."""
    lines = []
    for turn in history[-MAX_HISTORY_TURNS:]:
        role = str(turn.get("role", "")).lower()
        content = str(turn.get("content", "")).strip()
        if role in {"user", "assistant"} and content:
            lines.append(f"{role.upper()}: {content[:1000]}")
    return "\n".join(lines)


def build_user_prompt(message: str, history: list[dict]) -> str:
    transcript = format_history(history)
    if transcript:
        return f"CONVERSATION SO FAR:\n{transcript}\n\nLATEST MESSAGE:\n{message}"
    return f"MESSAGE:\n{message}"


def apply_rules(req: Requirements, message: str, history: list[dict]) -> Requirements:
    """Enforce the prompt rules deterministically on whatever the LLM returned."""
    update: dict = {}
    if req.controller is None and req.wifi:
        update["controller"] = "esp32"

    user_text = " ".join([message] + [t.get("content", "") for t in history if t.get("role") == "user"])
    if wants_defaults(user_text):
        defaults = []
        if req.power is None:
            update["power"] = "usb"
            defaults.append("power: usb")
        if defaults:
            update["notes"] = [*req.notes, f"defaults chosen ({', '.join(defaults)})"]
        update["missing_questions"] = []
    else:
        update["missing_questions"] = req.missing_questions[:MAX_QUESTIONS]
    return req.model_copy(update=update)


def extract_requirements(
    message: str,
    history: list[dict] | None = None,
    llm: LLMClient | None = None,
    fixture: str = DEFAULT_FIXTURE,
) -> Requirements:
    """Extract `Requirements` from the latest message plus prior turns."""
    history = history or []
    llm = llm or get_llm()
    req = llm.chat_json(SYSTEM_PROMPT, build_user_prompt(message, history), Requirements, fixture=fixture)
    return apply_rules(req, message, history)
