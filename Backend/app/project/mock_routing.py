"""
MOCK MODE ONLY: choose a canned LLM fixture from keywords in the user's message,
so the UI demo flow can run offline (LLM_MODE=mock). In live mode the fixture
name is ignored by `LLMClient`, so this has no effect on real answers.
"""

import re

# (pattern, fixture), first match wins; checked case-insensitively against the message
DECOMPOSE_RULES: list[tuple[str, str]] = [
    (r"plant monitor|monitor (my|the) plant|humidity|light level", "decompose_plant_monitor"),
    (r"temperature", "decompose_temperature_alarm"),
    (r"\bgas\b", "decompose_gas_alarm"),
    (r"motion|walks? past|\bpir\b", "decompose_motion_light"),
    (r"irrigat|water (my|the)|soil|pump", "decompose_irrigation"),
]
MODIFY_RULES: list[tuple[str, str]] = [
    (r"\b(uno|arduino)\b", "modify_replace_controller"),
    (r"\besp32\b", "modify_replace_controller_esp32"),
    (r"(remove|without|no|turn off|disable|drop).{0,20}wi-?fi|wi-?fi.{0,12}\b(off|not needed)", "modify_set_wifi_off"),
    (r"(add|turn on|enable|with).{0,20}wi-?fi|wi-?fi.{0,12}\bon\b", "modify_set_wifi_on"),
    (r"rename|call it|name it", "modify_rename"),
    (r"light sensor|light level", "modify_add_light_sensor"),
    (r"soil sensor", "modify_add_soil_sensor"),
    (r"hold|seconds", "modify_set_parameter"),
]
INTENT_RULES: list[tuple[str, str]] = [
    (r"\b(better|improve|accha|behtar)\b", "intent_improve"),
    (r"no wiring|not working|doesn'?t work|nahi (chal|jal|kaam)|broken|problem|issue", "intent_problem"),
    (r"\b(new project|ab ek|instead build)\b", "intent_new_project"),
    (r"\?\s*$|^(why|how|what|which|kitna|kya)\b", "intent_question"),
]
DEFAULTS = {"decompose": "decompose_plant_monitor", "modify": "modify_unclear", "intent": "intent"}


def pick_fixture(kind: str, message: str) -> str:
    """Fixture for a "decompose", "modify" or "intent" call, chosen from keywords (default if none match)."""
    rules = {"decompose": DECOMPOSE_RULES, "modify": MODIFY_RULES, "intent": INTENT_RULES}[kind]
    text = message.lower()
    return next((fixture for pattern, fixture in rules if re.search(pattern, text)), DEFAULTS[kind])
