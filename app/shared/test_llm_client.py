"""Tests for the NVIDIA Nemotron client.

httpx2's MockTransport is used so the real request/response plumbing is
exercised (headers, URL, JSON parsing, error mapping) without a network call
or a key. No test in this file can reach the provider.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

import httpx2
import pytest

from app.shared import llm_client
from app.shared.llm_client import LLMUnavailableError, chat_completion, close_client


@dataclass
class _Settings:
    nvidia_api_key: str | None = "nvapi-test"
    nvidia_base_url: str = "https://integrate.example/v1"


def _patch_settings(
    monkeypatch: pytest.MonkeyPatch, key: str | None = "nvapi-test"
) -> None:
    monkeypatch.setattr(
        llm_client, "get_settings", lambda: _Settings(nvidia_api_key=key)
    )


def _client(handler: Callable[[httpx2.Request], httpx2.Response]) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.MockTransport(handler))


def _completion_body(
    text: str = '{"message_type": "CONTEXT", "confidence": 0.5}',
) -> str:
    return json.dumps(
        {
            "id": "cmpl-1",
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": text}}
            ],
        }
    )


class TestChatCompletion:
    async def test_no_key_raises_without_a_request(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_settings(monkeypatch, key=None)
        called = False

        def handler(request: httpx2.Request) -> httpx2.Response:  # pragma: no cover
            nonlocal called
            called = True
            return httpx2.Response(200, text=_completion_body())

        with pytest.raises(LLMUnavailableError, match="NVIDIA_API_KEY"):
            await chat_completion(
                model="nvidia/fake",
                messages=[{"role": "user", "content": "hi"}],
                max_tokens=10,
                client=_client(handler),
            )
        assert called is False

    async def test_sends_bearer_token_to_chat_completions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_settings(monkeypatch)
        seen: dict[str, object] = {}

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("Authorization")
            seen["body"] = json.loads(request.content)
            return httpx2.Response(200, text=_completion_body("ok"))

        result = await chat_completion(
            model="nvidia/fake",
            messages=[{"role": "user", "content": "hello"}],
            max_tokens=25,
            client=_client(handler),
        )

        assert result.text == "ok"
        assert result.model == "nvidia/fake"
        assert result.latency_ms >= 0
        assert seen["url"] == "https://integrate.example/v1/chat/completions"
        assert seen["auth"] == "Bearer nvapi-test"
        body = seen["body"]
        assert isinstance(body, dict)
        assert body["model"] == "nvidia/fake"
        assert body["max_tokens"] == 25
        assert body["temperature"] == 0.0

    async def test_requests_disable_reasoning_so_a_small_token_budget_is_answered(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The current Nemotron models think first and spend the whole budget.

        With a classifier budget of 120 tokens the reasoning trace fills it and
        `content` comes back null, which maps to LLMUnavailableError and makes
        every message fall back. The request must turn thinking off.
        """

        _patch_settings(monkeypatch)
        seen: dict[str, object] = {}

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen["body"] = json.loads(request.content)
            return httpx2.Response(200, text=_completion_body("ok"))

        await chat_completion(
            model="nvidia/fake",
            messages=[{"role": "user", "content": "hello"}],
            max_tokens=120,
            client=_client(handler),
        )

        body = seen["body"]
        assert isinstance(body, dict)
        assert body["chat_template_kwargs"] == {"enable_thinking": False}

    async def test_http_error_becomes_llm_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_settings(monkeypatch)

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(503, text="upstream unavailable")

        with pytest.raises(LLMUnavailableError, match="HTTPStatusError"):
            await chat_completion(
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                max_tokens=5,
                client=_client(handler),
            )

    async def test_malformed_json_body_becomes_llm_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_settings(monkeypatch)

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(200, text="not json")

        with pytest.raises(LLMUnavailableError, match="malformed"):
            await chat_completion(
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                max_tokens=5,
                client=_client(handler),
            )

    async def test_missing_choices_becomes_llm_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_settings(monkeypatch)

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(200, text='{"choices": []}')

        with pytest.raises(LLMUnavailableError, match="malformed"):
            await chat_completion(
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                max_tokens=5,
                client=_client(handler),
            )

    async def test_empty_completion_becomes_llm_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_settings(monkeypatch)

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(200, text=_completion_body("   "))

        with pytest.raises(LLMUnavailableError, match="empty"):
            await chat_completion(
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                max_tokens=5,
                client=_client(handler),
            )


def test_pytest_runs_without_a_key_even_when_dotenv_has_one() -> None:
    """Settings reads `.env`, so a real key must not reach the test run.

    Without this, the suite made live provider calls as soon as the
    developer added a key to `.env`, and a model's concept order decided
    whether a unit test passed.
    """

    from app.config import get_settings

    assert not get_settings().nvidia_api_key


class TestClientLifecycle:
    async def test_close_client_is_safe_when_never_created(self) -> None:
        await close_client()

    async def test_get_client_is_a_singleton(self) -> None:
        first = llm_client.get_client()
        second = llm_client.get_client()
        assert first is second
        await close_client()
