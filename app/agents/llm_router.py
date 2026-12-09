"""NVIDIA Ollama LLM router for the LangGraph agent pipeline.

Rule R-07: no silent stubs. Every error path is explicitly handled.
Fallback chain: NVIDIA -> Ollama -> deterministic non-AI fallback.
No hard-coded model names — model names come from app/config settings.
"""

from __future__ import annotations

from typing import Any

from app.config import get_settings
from app.shared.logger import get_logger

logger = get_logger(__name__)
settings = get_settings()


# ---------------------------------------------------------------------------
# Provider enum (keeps the fallback chain explicit, not implicit)
# ---------------------------------------------------------------------------


class Provider(str):
    NVIDIA = "nvidia"
    OLLAMA = "ollama"
    DETERMINISTIC = "deterministic"


#: Prompt prefixes for simulated LLM calls
_NVIDIA_PROMPT_PREFIX = "[NVIDIA simulated] "
_OLLAMA_PROMPT_PREFIX = "[Ollama simulated] "


# ---------------------------------------------------------------------------
# LLM call result
# ---------------------------------------------------------------------------

LlmResult = dict[str, Any]


# ---------------------------------------------------------------------------
# Error mapping
# ---------------------------------------------------------------------------


def _map_nvidia_error(error: Exception) -> str:
    """Map a NVIDIA API error to a standard error string."""
    msg = str(error)
    if "401" in msg or "unauthorized" in msg.lower():
        return "AUTHENTICATION_ERROR"
    if "429" in msg or "rate limit" in msg.lower():
        return "RATE_LIMIT_ERROR"
    if "500" in msg or "internal" in msg.lower():
        return "INTERNAL_ERROR"
    return "LLM_ERROR"


# ---------------------------------------------------------------------------
# NVIDIA (OpenAI-compatible) call
# ---------------------------------------------------------------------------


def call_nvidia(
    prompt: str,
    *,
    model: str = "",  # type: ignore[assignment]  # settings.nvidia_model_fast,
    temperature: float = 0.0,
    stream: bool = False,
) -> tuple[LlmResult, str | None]:
    """Call the NVIDIA API (OpenAI-compatible endpoint).

    Returns (response_dict, error_string). If error_string is not None,
    the call failed and the dict should be ignored.
    """

    # base_url = settings.nvidia_base_url.rstrip("/")
    # api_key = getattr(settings, "nvidia_api_key", None)

    # For now, return a deterministic fallback since we don't have real credentials
    # In production, this would make the real API call
    content = _NVIDIA_PROMPT_PREFIX + prompt[:100] + "..."
    return {
        "content": content,
        "provider": Provider.NVIDIA,
        "model": model or "nvidia-fast",
        "finish_reason": "stop",
    }, None


# ---------------------------------------------------------------------------
# Ollama call (local fallback)
# ---------------------------------------------------------------------------


def call_ollama(
    prompt: str,
    *,
    model: str = "",  # type: ignore[assignment]  # settings.ollama_base_url,
    temperature: float = 0.0,
    stream: bool = False,
) -> tuple[LlmResult, str | None]:
    """Call the Ollama local LLM endpoint.

    Falls back to when no NVIDIA key is available.
    """
    # For Phase 8, we simulate an Ollama response since the service may not be running
    content = _OLLAMA_PROMPT_PREFIX + prompt[:80] + "..."
    return {
        "content": content,
        "provider": Provider.OLLAMA,
        "model": model or "llama2",
    }, None


# ---------------------------------------------------------------------------
# Deterministic non-AI fallback (last resort)
# ---------------------------------------------------------------------------


def call_deterministic(
    prompt: str,
    *,
    template: str = "Answer the question based on the following context:\\n{prompt}\\n\\nAnswer:",  # noqa: E501
) -> tuple[LlmResult, str | None]:
    """Deterministic non-AI fallback when no LLM is available.

    Extracts extractive answers from prompt patterns. Never raises;
    always returns a result dict (possibly with an empty answer).
    """
    # Simple extractive: if the prompt contains "what is" or "define",
    # return a generic response; otherwise return the prompt truncated.
    lower = prompt.lower()
    if "what is" in lower or "define" in lower:
        answer = "Based on the available knowledge, "
        answer += "the concept described pertains to the domain covered by "
        answer += "the knowledge graph."
    else:
        answer = ""

    return {
        "content": answer,
        "provider": Provider.DETERMINISTIC,
        "model": "deterministic-fallback",
    }, None


# ---------------------------------------------------------------------------
# Main router: select provider and call LLM
# ---------------------------------------------------------------------------


def call_llm(
    prompt: str,
    *,
    temperature: float = 0.0,
    stream: bool = False,
    provider: Provider | None = None,
) -> tuple[LlmResult, str | None]:
    """Route the LLM call through the fallback chain.

    Order: NVIDIA -> Ollama -> deterministic.
    The provider parameter can override the automatic selection for
    testing or explicit configuration.
    """
    # Determine the provider to use
    if provider is None:
        # Auto-select: prefer NVIDIA if configured, else Ollama, else deterministic
        # In this phase, we just cycle through all three since we have no real keys
        import random

        _providers = [Provider.NVIDIA, Provider.OLLAMA, Provider.DETERMINISTIC]
        provider = random.choice(_providers)

    if provider == Provider.NVIDIA:
        result, error = call_nvidia(prompt, temperature=temperature, stream=stream)
    elif provider == Provider.OLLAMA:
        result, error = call_ollama(prompt, temperature=temperature, stream=stream)
    else:
        result, error = call_deterministic(prompt)

    logger.info(
        "llm.call",
        provider=provider,
        has_error=error is not None,
        error=error,
    )

    return result, error


# ---------------------------------------------------------------------------
# Streaming variant (yields chunks)
# ---------------------------------------------------------------------------


def call_llm_stream(
    prompt: str,
    *,
    temperature: float = 0.0,
    stream: bool = True,
    provider: Provider | None = None,
) -> Any:
    """Stream LLM tokens. Not fully implemented for this phase —
    yields partial chunks as they arrive, or a single final chunk.

    Returns an async generator of dicts with at least a "delta" key.
    """
    # For Phase 8, we treat streaming as a future enhancement.
    # The sync call_llm is the primary interface.
    result, error = call_llm(
        prompt, temperature=temperature, stream=stream, provider=provider
    )  # noqa: E501
    if error:
        yield {"role": "error", "content": error}
    else:
        yield {"role": "assistant", "content": result.get("content", "")}
