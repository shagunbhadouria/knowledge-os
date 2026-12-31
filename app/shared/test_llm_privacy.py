"""Unvetted content must never reach an external LLM prompt (privacy audit)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.query import service
from app.retrieval import vector as vector_module


def _item(node_id: str, text: str, *, unvetted: bool) -> dict[str, Any]:
    return {
        "id": node_id,
        "node_type": "Source",
        "text": text,
        "properties": {"unvetted": unvetted},
    }


def test_partition_removes_unvetted_items() -> None:
    from app.shared.llm_privacy import partition_for_external_llm

    allowed, blocked = partition_for_external_llm(
        [
            _item("source:vetted", "safe text", unvetted=False),
            _item("source:raw", "UNVETTED CANARY", unvetted=True),
        ]
    )
    assert [item["id"] for item in allowed] == ["source:vetted"]
    assert [item["id"] for item in blocked] == ["source:raw"]


async def test_query_prompt_excludes_unvetted_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = SimpleNamespace(
        nvidia_api_key="test-key",
        nvidia_model_smart="test-model",
    )
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    captured: list[str] = []

    async def fake_completion(**kwargs: Any) -> SimpleNamespace:
        messages = kwargs["messages"]
        captured.append(" ".join(str(m["content"]) for m in messages))
        return SimpleNamespace(text="answer")

    monkeypatch.setattr("app.shared.llm_client.chat_completion", fake_completion)
    fused = [
        _item("source:vetted", "SAFE VETTED TEXT", unvetted=False),
        _item("source:raw", "UNVETTED SECRET CANARY", unvetted=True),
    ]

    answer = await service._llm_answer("question", fused)

    assert answer == "answer"
    assert captured and "SAFE VETTED TEXT" in captured[0]
    assert "UNVETTED SECRET CANARY" not in captured[0]


async def test_query_skips_llm_when_only_unvetted_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = SimpleNamespace(
        nvidia_api_key="test-key",
        nvidia_model_smart="test-model",
    )
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    called = False

    async def fake_completion(**kwargs: Any) -> SimpleNamespace:
        nonlocal called
        called = True
        return SimpleNamespace(text="answer")

    monkeypatch.setattr("app.shared.llm_client.chat_completion", fake_completion)
    fused = [_item("source:raw", "UNVETTED SECRET CANARY", unvetted=True)]

    assert await service._llm_answer("question", fused) is None
    assert called is False


class _FailingCollection:
    def aggregate(self, pipeline: object) -> object:
        raise RuntimeError("atlas vector search unavailable")


class _RecordingLogger:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))


async def test_atlas_vector_search_error_is_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recording = _RecordingLogger()
    monkeypatch.setattr(vector_module, "logger", recording)

    result = await vector_module._atlas_vector_search(
        _FailingCollection(), [0.0] * 384, 5
    )

    assert result is None
    assert any(
        event == "retrieval.atlas_vector_search_failed" for event, _ in recording.events
    )
