"""Tests for the five-type classifier.

The rule-based layer is the R-95 fallback and is tested exhaustively: it is
what runs in CI (no NVIDIA key) and what will run in production whenever the
provider is unavailable. The LLM layer is tested against a patched
`chat_completion` — never the network — for label parsing, disagreement and
every fallback path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from app.graph import classifier
from app.graph.classifier import (
    Classification,
    MessageType,
    _parse_llm_reply,
    classify_message,
    classify_rule_based,
)
from app.shared.event_schema import SourceType
from app.shared.llm_client import ChatCompletion, LLMUnavailableError


@dataclass
class _Settings:
    nvidia_api_key: str | None
    nvidia_model_fast: str = "nvidia/fake-fast"


def _with_key(monkeypatch: pytest.MonkeyPatch, key: str | None = "test-key") -> None:
    monkeypatch.setattr(
        classifier, "get_settings", lambda: _Settings(nvidia_api_key=key)
    )


class TestRuleBased:
    @pytest.mark.parametrize(
        "text",
        [
            "We decided to move the payments service to MongoDB.",
            "Going with JWT for the auth service.",
            "Agreed on 400 token chunks with 50 overlap.",
            "We chose Redis Streams over Kafka.",
        ],
    )
    def test_decision_markers(self, text: str) -> None:
        result = classify_rule_based(text, source_type=SourceType.SLACK)
        assert result.message_type is MessageType.DECISION
        assert result.method == "rule_based"

    @pytest.mark.parametrize(
        "text",
        [
            "Does anyone know why the deploy fails?",
            "How do we rotate the JWT keys?",
            "What happened to the nightly seed job?",
        ],
    )
    def test_questions(self, text: str) -> None:
        assert (
            classify_rule_based(text, source_type=SourceType.SLACK).message_type
            is MessageType.QUESTION
        )

    @pytest.mark.parametrize(
        "text",
        [
            "Fixed by pinning the neo4j driver to 5.x.",
            "Root cause was a missing migration on the analytics schema.",
            "The workaround is to restart the consumer group.",
        ],
    )
    def test_solutions(self, text: str) -> None:
        assert (
            classify_rule_based(text, source_type=SourceType.GITHUB).message_type
            is MessageType.SOLUTION
        )

    @pytest.mark.parametrize("text", ["lgtm", "thanks!", "+1", "ok", "  "])
    def test_noise(self, text: str) -> None:
        assert (
            classify_rule_based(text, source_type=SourceType.SLACK).message_type
            is MessageType.NOISE
        )

    def test_context_fallback_for_substantive_prose(self) -> None:
        result = classify_rule_based(
            "The retrieval service reads embeddings from the same collection.",
            source_type=SourceType.FILE,
        )
        assert result.message_type is MessageType.CONTEXT

    def test_decision_beats_question_mark(self) -> None:
        # A decision recorded as a question ("we're going with X?") is still
        # the decision marker the Blueprint names - decisions come first.
        result = classify_rule_based(
            "We decided on Postgres for analytics, right?", source_type=SourceType.SLACK
        )
        assert result.message_type is MessageType.DECISION

    def test_noise_beats_decision_marker_in_one_word(self) -> None:
        # "decided" alone is not a decision; the noise gate runs first so the
        # graph cannot grow Decision nodes from acknowledgements.
        assert (
            classify_rule_based("decided", source_type=SourceType.SLACK).message_type
            is MessageType.NOISE
        )

    def test_url_only_message_is_noise(self) -> None:
        assert (
            classify_rule_based(
                "https://example.com/a/very/long/path?query=1",
                source_type=SourceType.SLACK,
            ).message_type
            is MessageType.NOISE
        )

    def test_rule_confidences_are_below_certainty(self) -> None:
        # A rule hit is a heuristic; claiming 1.0 would make it
        # indistinguishable from a measured result downstream.
        result = classify_rule_based(
            "We decided to use Redis.", source_type=SourceType.SLACK
        )
        assert 0.0 < result.confidence < 1.0

    def test_is_deterministic(self) -> None:
        text = "We decided to use Redis Streams."
        first = classify_rule_based(text, source_type=SourceType.SLACK)
        second = classify_rule_based(text, source_type=SourceType.SLACK)
        assert first == second


class TestLlmReplyParsing:
    def test_parses_valid_json(self) -> None:
        label, confidence = _parse_llm_reply(
            '{"message_type": "DECISION", "confidence": 0.91}'
        )
        assert label is MessageType.DECISION
        assert confidence == pytest.approx(0.91)

    def test_tolerates_prose_around_json(self) -> None:
        label, _ = _parse_llm_reply(
            'Sure. {"message_type": "QUESTION", "confidence": 0.7} Hope that helps.'
        )
        assert label is MessageType.QUESTION

    def test_clamps_confidence(self) -> None:
        _, confidence = _parse_llm_reply('{"message_type": "NOISE", "confidence": 4}')
        assert confidence == 1.0

    @pytest.mark.parametrize(
        "raw",
        [
            "no json here",
            "{not json}",
            '{"message_type": "MAYBE", "confidence": 0.5}',
            '{"message_type": "DECISION"}',
        ],
    )
    def test_invalid_replies_raise(self, raw: str) -> None:
        with pytest.raises(LLMUnavailableError):
            _parse_llm_reply(raw)


class TestClassifyMessage:
    async def test_no_key_uses_rules_and_reports_why(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _with_key(monkeypatch, key=None)

        result = await classify_message(
            "We decided to use Redis Streams.", source_type=SourceType.SLACK
        )

        assert result.message_type is MessageType.DECISION
        assert result.method == "rule_based"
        assert result.fallback_reason == "no_api_key"

    async def test_llm_result_is_used_when_available(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _with_key(monkeypatch)

        async def completion(**kwargs: Any) -> ChatCompletion:
            return ChatCompletion(
                text='{"message_type": "CONTEXT", "confidence": 0.66}',
                model="nvidia/fake-fast",
                latency_ms=12.0,
            )

        monkeypatch.setattr(classifier, "chat_completion", completion)

        result = await classify_message(
            "The service reads from the embeddings collection.",
            source_type=SourceType.FILE,
        )

        assert result.message_type is MessageType.CONTEXT
        assert result.method == "llm"
        assert result.model == "nvidia/fake-fast"

    async def test_provider_failure_falls_back_with_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _with_key(monkeypatch)

        async def failing(**kwargs: Any) -> ChatCompletion:
            raise LLMUnavailableError("provider call failed: TimeoutException")

        monkeypatch.setattr(classifier, "chat_completion", failing)

        result = await classify_message(
            "Fixed by pinning the driver.", source_type=SourceType.GITHUB
        )

        assert result.message_type is MessageType.SOLUTION
        assert result.method == "rule_based"
        assert result.fallback_reason is not None
        assert "TimeoutException" in result.fallback_reason

    async def test_malformed_reply_falls_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _with_key(monkeypatch)

        async def malformed(**kwargs: Any) -> ChatCompletion:
            return ChatCompletion(
                text="I think it is a decision", model="m", latency_ms=1.0
            )

        monkeypatch.setattr(classifier, "chat_completion", malformed)

        result = await classify_message(
            "We decided to use Kafka.", source_type=SourceType.SLACK
        )

        assert result.method == "rule_based"
        assert result.message_type is MessageType.DECISION

    async def test_explicit_decision_survives_an_llm_noise_label(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _with_key(monkeypatch)

        async def noise(**kwargs: Any) -> ChatCompletion:
            return ChatCompletion(
                text='{"message_type": "NOISE", "confidence": 0.9}',
                model="m",
                latency_ms=1.0,
            )

        monkeypatch.setattr(classifier, "chat_completion", noise)

        result = await classify_message(
            "We decided to move the analytics module back to Postgres.",
            source_type=SourceType.SLACK,
        )

        assert result.message_type is MessageType.DECISION
        # Provenance says the LLM answered; the label is the rule's. That is
        # intentional and visible, not silent.
        assert result.method == "llm"


class TestClassificationModel:
    def test_confidence_is_float(self) -> None:
        classification = Classification(MessageType.CONTEXT, 0.4, "rule_based")
        assert isinstance(classification.confidence, float)
