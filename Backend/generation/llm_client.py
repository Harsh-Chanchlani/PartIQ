"""
Backward-compatible wrapper around `Backend.generation.llm_provider`.

All LLM operations now route through the centralized provider abstraction in
`llm_provider.py` (defaulting to HPC-hosted vLLM Qwen3-32B over SSH tunnel).
"""

from Backend.generation.llm_provider import (  # noqa: F401
    BaseLLMProvider,
    HPC_UNREACHABLE_MSG,
    LLMAuthError,
    LLMConnectionError,
    LLMContextLengthError,
    LLMError,
    LLMModelNotFoundError,
    LLMResponseError,
    LLMServerError,
    LLMTimeoutError,
    OpenAICompatibleProvider,
    UnifiedLLMProvider,
    VLLMProvider,
    _strip_reasoning,
    create_llm_provider,
    estimate_messages_tokens,
    estimate_tokens,
    parse_json_object,
)


class LLMClient(OpenAICompatibleProvider):
    """Alias preserved for compatibility with existing callers/tests."""
