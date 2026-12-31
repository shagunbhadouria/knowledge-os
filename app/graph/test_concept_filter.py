"""Junk concepts must not reach the graph (Group B2).

File formats, filenames, branch names and generic words are not topics.
The filter applies to the LLM reply and to the rule-based fallback.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.graph import concepts as concepts_module
from app.graph.concepts import extract_concepts
from app.shared.event_schema import SourceType, UnifiedEvent

_OCCURRED = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
_JUNK = ["UI2", "PDF", "DOCX", "Query", "lightweight", "communication channels"]


def _event(
    *,
    content: str,
    metadata: dict[str, object] | None = None,
) -> UnifiedEvent:
    return UnifiedEvent(
        source_type=SourceType.SLACK,
        external_id="slack:C1:ts1",
        event_type="message",
        content=content,
        author="Priya Sharma",
        occurred_at=_OCCURRED,
        url="https://slack.example/archives/C1/p1",
        metadata=metadata or {},
    )


@pytest.mark.parametrize("junk", _JUNK)
async def test_rule_fallback_drops_each_junk_example(
    monkeypatch: pytest.MonkeyPatch, junk: str
) -> None:
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "nvidia_api_key", "")
    result = await extract_concepts(
        _event(content=f"The PDF file for {junk} is in the repo.")
    )
    assert result == []


async def test_rule_fallback_keeps_real_topics_next_to_junk() -> None:
    result = await extract_concepts(
        _event(content="We moved authentication to JWT. See notes_os.pdf.")
    )
    assert result == ["authentication", "JWT"]


@pytest.mark.parametrize(
    "metadata",
    [
        {"repo": "fix/UI-2"},
        {"channel": "#communication-channels"},
        {"filename": "lecture_notes_os.pdf"},
    ],
)
async def test_metadata_names_are_not_concepts(
    monkeypatch: pytest.MonkeyPatch, metadata: dict[str, object]
) -> None:
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "nvidia_api_key", "")
    assert await extract_concepts(_event(content="   ", metadata=metadata)) == []


async def test_llm_reply_is_filtered(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "nvidia_api_key", "test-key")
    reply = (
        '["UI2", "PDF", "DOCX", "Query", "lightweight", '
        '"communication channels", "JWT", "MongoDB"]'
    )
    completion = SimpleNamespace(text=reply)
    monkeypatch.setattr(concepts_module, "chat_completion", _async_return(completion))

    result = await extract_concepts(_event(content="We use JWT and MongoDB."))
    assert result == ["JWT", "MongoDB"]


async def test_llm_prompt_forbids_junk(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "nvidia_api_key", "test-key")
    captured: list[list[dict[str, str]]] = []

    async def fake_completion(**kwargs: object) -> SimpleNamespace:
        messages = kwargs["messages"]
        assert isinstance(messages, list)
        captured.append(messages)
        return SimpleNamespace(text='["JWT"]')

    monkeypatch.setattr(concepts_module, "chat_completion", fake_completion)
    await extract_concepts(_event(content="We use JWT."))

    prompt = " ".join(message["content"] for message in captured[0]).lower()
    assert "file format" in prompt
    assert "filename" in prompt
    assert "branch" in prompt
    assert "generic" in prompt


async def test_rule_fallback_drops_numbers_and_css_values() -> None:
    content = "Common values: 1 3 255 150 105px 36px 2rem 50% 0.5 padding."
    result = await extract_concepts(_event(content=content))
    assert result == []


def test_numeric_and_css_values_are_junk_concepts() -> None:
    from app.graph.concepts import is_junk_concept

    for value in ("1", "3", "255", "150", "105px", "36px", "2rem", "50%", "750.02px"):
        assert is_junk_concept(value) is True
    assert is_junk_concept("JWT") is False


def _async_return(value: object) -> Callable[..., Awaitable[object]]:
    async def _call(**_: object) -> object:
        return value

    return _call
