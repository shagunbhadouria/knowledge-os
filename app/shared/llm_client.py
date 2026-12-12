"""NVIDIA Nemotron client over the OpenAI-compatible chat-completions API.

One POST endpoint, one response shape. It is implemented on `httpx2`'s
AsyncClient — a dependency this project already has for Authlib — instead
of adding the `openai` SDK: the SDK buys a typed client for a request this
module already owns, at the cost of another dependency to pin and audit
(R-11). Swapping to the SDK later is a change to this file only.

Owner decision recorded in the CHANGELOG (2026-12-06): `NVIDIA_API_KEY` is
optional. "No key" is not an error condition to swallow — it is a state the
caller must be able to detect, so it raises `LLMUnavailableError` and every
caller (currently app/graph/classifier.py) falls back deliberately and
logs it (Blueprint 8.1, R-95).

Rule R-96 requires every LLM call to be logged with inputs, outputs,
latency and cost. This project resolved the input/output half of that per
CR-02 in Phase 5: log SHAPES (character counts), never content, because the
classification input is ingested customer content and logging it would be a
privacy leak (A09 vs R-96). Cost is unknown for the free tier, so model and
token counts are recorded and cost is left to the provider dashboard.

R-38: no timeout literals here — `LLM_REQUEST_TIMEOUT_SECONDS`.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

import httpx2

from app.config import get_settings
from app.shared.constants import (
    LLM_REQUEST_TIMEOUT_SECONDS,
    LLM_TEMPERATURE_DETERMINISTIC,
)
from app.shared.logger import get_logger

logger = get_logger(__name__)

_client: httpx2.AsyncClient | None = None


class LLMUnavailableError(RuntimeError):
    """No key configured, or the provider call failed.

    One exception type for both because every caller's response is the same:
    use the deterministic fallback and log why. The message carries the
    reason, and it is logged, never returned to a user.
    """


@dataclass(frozen=True)
class ChatCompletion:
    """The parts of a chat completion this project actually uses."""

    text: str
    model: str
    latency_ms: float


def get_client() -> httpx2.AsyncClient:
    """Process-wide HTTP client so connections are reused across messages."""

    global _client
    if _client is None:
        _client = httpx2.AsyncClient(timeout=LLM_REQUEST_TIMEOUT_SECONDS)
    return _client


async def close_client() -> None:
    """Close the pooled client. Called from the app lifespan on shutdown."""

    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def chat_completion(
    *,
    model: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    temperature: float = LLM_TEMPERATURE_DETERMINISTIC,
    client: httpx2.AsyncClient | None = None,
) -> ChatCompletion:
    """POST /chat/completions and return the first choice's text.

    `model`, `base_url` and the key all come from Settings — this module
    never hard-codes a model name (Blueprint 7.1). `client` is injectable so
    tests use an httpx2 MockTransport and never touch the network.
    """

    settings = get_settings()
    if not settings.nvidia_api_key:
        raise LLMUnavailableError("NVIDIA_API_KEY is not configured")

    url = f"{settings.nvidia_base_url.rstrip('/')}/chat/completions"
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }

    http = client or get_client()
    started = logger.bind(llm_model=model)
    started_at = time.perf_counter()
    try:
        response = await http.post(
            url,
            json=payload,
            headers={
                "Authorization": f"Bearer {settings.nvidia_api_key}",
                "Content-Type": "application/json",
            },
        )
        response.raise_for_status()
    except httpx2.HTTPError as exc:
        # Includes timeouts, connection errors and non-2xx responses. The
        # response body is deliberately not logged: it may echo prompt
        # content back (A09).
        started.warning("llm.call_failed", error=type(exc).__name__)
        raise LLMUnavailableError(
            f"provider call failed: {type(exc).__name__}"
        ) from exc

    # Measured here rather than read from `response.elapsed`: elapsed is only
    # populated when the request went through a Client, and an injected
    # MockTransport transport in tests must measure the same way as
    # production.
    latency_ms = (time.perf_counter() - started_at) * 1000.0
    try:
        body = response.json()
        text = body["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        started.warning("llm.malformed_response", error=type(exc).__name__)
        raise LLMUnavailableError("malformed provider response") from exc

    if not isinstance(text, str) or not text.strip():
        started.warning("llm.empty_completion")
        raise LLMUnavailableError("provider returned an empty completion")

    started.info(
        "llm.call",
        latency_ms=round(latency_ms, 1),
        prompt_chars=sum(len(message["content"]) for message in messages),
        completion_chars=len(text),
        max_tokens=max_tokens,
    )
    return ChatCompletion(text=text, model=model, latency_ms=latency_ms)


async def chat_completion_stream(
    *,
    model: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    temperature: float = LLM_TEMPERATURE_DETERMINISTIC,
    client: httpx2.AsyncClient | None = None,
) -> AsyncGenerator[str, None]:
    """Stream chat completion tokens from the NVIDIA API.

    Yields raw text chunks as they arrive. If NVIDIA_API_KEY is not
    configured, yields a single chunk with error text and raises
    LLMUnavailableError (caller should fall back to deterministic).

    Report file:line audit logs per R-96 (shape-only, never content).
    """

    settings = get_settings()
    if not settings.nvidia_api_key:
        # No key: emit error chunk and raise
        error_msg = "NVIDIA_API_KEY is not configured"
        yield json.dumps({"event": "error", "text": error_msg})
        raise LLMUnavailableError(error_msg)

    url = f"{settings.nvidia_base_url.rstrip('/')}/chat/completions"
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
    }

    http = client or get_client()
    started = logger.bind(llm_model=model)
    started_at = time.perf_counter()
    # http.stream, not http.post: post() buffers the whole response before
    # returning, so "streaming" delivered every token at once at the end.
    try:
        async with http.stream(
            "POST",
            url,
            json=payload,
            headers={
                "Authorization": f"Bearer {settings.nvidia_api_key}",
                "Content-Type": "application/json",
            },
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                chunk = _stream_chunk(line, started, started_at)
                if chunk:
                    yield chunk
    except httpx2.HTTPError as exc:
        started.warning("llm.call_failed", error=type(exc).__name__)
        error_msg = f"provider call failed: {type(exc).__name__}"
        raise LLMUnavailableError(error_msg) from exc


def _stream_chunk(line: str, log: Any, started_at: float) -> str:
    """The text of one SSE line from the provider ("" for non-tokens)."""

    line = line.strip()
    if not line:
        return ""
    if line.startswith("data:"):
        line = line[5:].strip()
    if line == "[DONE]":
        return ""
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return ""
    choices = data.get("choices") or []
    if not choices:
        return ""
    chunk = (choices[0].get("delta") or {}).get("content") or ""
    if not chunk:
        return ""
    latency_ms = (time.perf_counter() - started_at) * 1000.0
    log.info("llm.stream", latency_ms=round(latency_ms, 1), chunk_len=len(chunk))
    return chunk
