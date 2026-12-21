"""Tests for app/ingestion/pipeline.py.

Phase 6 changed this module's contract: a non-private event now goes all the
way to the graph and ends up "processed" instead of "pending". The tests
below assert that new contract, and inject the three Phase 6 stages so the
suite needs no Neo4j, no model and no network.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from bson import ObjectId
from pydantic import ValidationError

from app.entity_resolution import review_queue
from app.entity_resolution.merge_undo import MergeEvent
from app.entity_resolution.resolver import ResolutionDecision, ResolutionResult
from app.graph.classifier import Classification, MessageType
from app.graph.writer import GraphWriteResult
from app.ingestion import pipeline
from app.ingestion.pipeline import (
    ProcessingOutcome,
    _default_resolve_author,
    process_raw_event,
)
from app.ingestion.testing_support import FakeRawEventsCollection
from app.shared.errors import NotFoundError
from app.shared.event_schema import PrivacyLevel, SourceType, UnifiedEvent


def _event_dict(content: str, author: str | None = "Priya Sharma") -> dict[str, Any]:
    return {
        "source_type": "slack",
        "external_id": f"slack:C1:{abs(hash(content))}",
        "event_type": "message",
        "content": content,
        "author": author,
        "occurred_at": datetime(2026, 3, 1, tzinfo=UTC).isoformat(),
        "url": "https://slack.example/archives/C1/p1",
        "parent_external_id": None,
        "metadata": {"channel": "#auth-service"},
    }


def _seed(
    fake: FakeRawEventsCollection,
    content: str,
    status: str = "pending",
    author: str | None = "Priya Sharma",
) -> str:
    object_id = ObjectId()
    fake.docs.append(
        {
            "_id": object_id,
            "external_id": f"ext-{object_id}",
            "processing_status": status,
            "privacy_level": "internal_knowledge",
            "error_message": None,
            "normalized_event": _event_dict(content, author),
        }
    )
    return str(object_id)


def _classifier(level: PrivacyLevel) -> AsyncMock:
    return AsyncMock(return_value=level)


def _stages(
    *,
    message_type: MessageType = MessageType.CONTEXT,
    author: str | None = "Priya Sharma",
) -> tuple[AsyncMock, AsyncMock, AsyncMock]:
    classify = AsyncMock(return_value=Classification(message_type, 0.8, "rule_based"))
    resolve = AsyncMock(return_value=author)
    write = AsyncMock(
        return_value=GraphWriteResult(
            external_id="ext-1",
            source_created=True,
            entity_canonical_name=author or "unknown",
        )
    )
    return classify, resolve, write


async def _process(raw_id: str, stages: tuple[AsyncMock, AsyncMock, AsyncMock]) -> Any:
    classify, resolve, write = stages
    return await process_raw_event(
        raw_id, classify=classify, resolve_author=resolve, write=write
    )


async def test_private_content_is_excluded_and_level_recorded(
    _raw_events: FakeRawEventsCollection,
) -> None:
    raw_id = _seed(_raw_events, "HR thing")
    _, _, write = _stages()
    with patch.object(
        pipeline, "classify_privacy", _classifier(PrivacyLevel.HR_MATTER)
    ):
        outcome = await _process(raw_id, _stages())

    assert outcome is ProcessingOutcome.EXCLUDED_PRIVATE
    assert _raw_events.docs[0]["processing_status"] == "excluded_private"
    assert _raw_events.docs[0]["privacy_level"] == "hr_matter"
    write.assert_not_awaited()


@pytest.mark.parametrize(
    "level", [PrivacyLevel.PUBLIC_KNOWLEDGE, PrivacyLevel.INTERNAL_KNOWLEDGE]
)
async def test_public_and_internal_content_reaches_the_graph(
    _raw_events: FakeRawEventsCollection, level: PrivacyLevel
) -> None:
    raw_id = _seed(_raw_events, "we chose JWT")
    stages = _stages()
    with patch.object(pipeline, "classify_privacy", _classifier(level)):
        outcome = await _process(raw_id, stages)

    assert outcome is ProcessingOutcome.PROCESSED
    assert _raw_events.docs[0]["processing_status"] == "processed"
    assert _raw_events.docs[0]["privacy_level"] == level.value
    stages[2].assert_awaited_once()


async def test_classifier_receives_the_normalised_content(
    _raw_events: FakeRawEventsCollection,
) -> None:
    raw_id = _seed(_raw_events, "exact content")
    stages = _stages()
    with patch.object(
        pipeline, "classify_privacy", _classifier(PrivacyLevel.INTERNAL_KNOWLEDGE)
    ):
        await _process(raw_id, stages)

    call = stages[0].await_args
    assert call is not None
    event = call.args[0]
    assert event.content == "exact content"
    assert event.source_type is SourceType.SLACK


async def test_graph_stage_receives_classification_and_canonical_entity(
    _raw_events: FakeRawEventsCollection,
) -> None:
    raw_id = _seed(_raw_events, "We decided to use Redis.")
    classify, resolve, write = _stages(
        message_type=MessageType.DECISION, author="Priya Sharma"
    )
    with patch.object(
        pipeline, "classify_privacy", _classifier(PrivacyLevel.INTERNAL_KNOWLEDGE)
    ):
        await _process(raw_id, (classify, resolve, write))

    write_call = write.await_args
    assert write_call is not None
    args = write_call.args
    assert args[1].message_type is MessageType.DECISION
    assert args[2] == "Priya Sharma"


async def test_processed_event_stores_the_neo4j_node_ids_it_created(
    _raw_events: FakeRawEventsCollection,
) -> None:
    """Blueprint 2.7 step 12. Nothing stored these, so /ingest/status
    always reported neo4j_nodes_created 0."""

    raw_id = _seed(_raw_events, "We decided to use Redis.")
    classify, resolve, write = _stages(message_type=MessageType.DECISION)
    write.return_value = GraphWriteResult(
        external_id="slack:C1:1",
        source_created=True,
        entity_canonical_name="Priya Sharma",
        concept_names=["#auth-service", "Redis"],
        decision_id="dec-1",
    )
    with patch.object(
        pipeline, "classify_privacy", _classifier(PrivacyLevel.INTERNAL_KNOWLEDGE)
    ):
        await _process(raw_id, (classify, resolve, write))

    assert _raw_events.docs[0]["neo4j_node_ids"] == [
        "source:slack:C1:1",
        "concept:#auth-service",
        "concept:Redis",
        "entity:Priya Sharma",
        "decision:dec-1",
    ]
    assert _raw_events.docs[0]["processing_status"] == "processed"


async def test_graph_failure_leaves_the_event_pending(
    _raw_events: FakeRawEventsCollection,
) -> None:
    raw_id = _seed(_raw_events, "we chose JWT")
    classify, resolve, _ = _stages()
    failing = AsyncMock(side_effect=RuntimeError("neo4j down"))
    with (
        patch.object(
            pipeline, "classify_privacy", _classifier(PrivacyLevel.INTERNAL_KNOWLEDGE)
        ),
        pytest.raises(RuntimeError),
    ):
        await _process(raw_id, (classify, resolve, failing))

    # Not "processed": the event must be retried, then dead-lettered (R-88),
    # rather than reported as done while the graph never saw it.
    assert _raw_events.docs[0]["processing_status"] == "pending"


@pytest.mark.parametrize("status", ["processed", "excluded_private"])
async def test_already_finished_events_are_skipped_without_reclassifying(
    _raw_events: FakeRawEventsCollection, status: str
) -> None:
    raw_id = _seed(_raw_events, "x", status=status)
    mocked = _classifier(PrivacyLevel.INTERNAL_KNOWLEDGE)
    stages = _stages()
    with patch.object(pipeline, "classify_privacy", mocked):
        outcome = await _process(raw_id, stages)
    assert outcome is ProcessingOutcome.ALREADY_DONE
    mocked.assert_not_awaited()
    stages[2].assert_not_awaited()


async def test_processing_twice_gives_the_same_result(
    _raw_events: FakeRawEventsCollection,
) -> None:
    raw_id = _seed(_raw_events, "x")
    stages = _stages()
    with patch.object(
        pipeline, "classify_privacy", _classifier(PrivacyLevel.HR_MATTER)
    ):
        first = await _process(raw_id, stages)
        second = await _process(raw_id, stages)
    assert first is ProcessingOutcome.EXCLUDED_PRIVATE
    assert second is ProcessingOutcome.ALREADY_DONE
    assert _raw_events.docs[0]["processing_status"] == "excluded_private"


async def test_unreconstructable_event_is_marked_failed(
    _raw_events: FakeRawEventsCollection,
) -> None:
    raw_id = _seed(_raw_events, "x")
    _raw_events.docs[0]["normalized_event"] = {"content": "only content"}
    stages = _stages()
    with patch.object(
        pipeline, "classify_privacy", _classifier(PrivacyLevel.INTERNAL_KNOWLEDGE)
    ):
        with pytest.raises(ValidationError):
            await _process(raw_id, stages)

    assert _raw_events.docs[0]["processing_status"] == "failed"
    stages[2].assert_not_awaited()


@pytest.mark.parametrize("level", [PrivacyLevel.INTERNAL_KNOWLEDGE])
async def test_missing_document_raises_not_found_and_invalid_id_too(
    _raw_events: FakeRawEventsCollection, level: PrivacyLevel
) -> None:
    del level
    with pytest.raises(NotFoundError):
        await process_raw_event(str(ObjectId()))
    with pytest.raises(NotFoundError):
        await process_raw_event("not-an-object-id")


class TestDefaultAuthorResolution:
    async def test_auto_merge_returns_canonical_name(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def resolver(*args: Any, **kwargs: Any) -> ResolutionResult:
            return ResolutionResult(
                name="ps2024",
                decision=ResolutionDecision.AUTO_MERGE,
                confidence=0.95,
                matched_canonical_name="Priya Sharma",
            )

        monkeypatch.setattr(pipeline, "resolve_entity", resolver)

        # Mock record_merge to avoid Neo4j/MongoDB calls
        async def mock_record_merge(
            *args: Any,
            **kwargs: Any,
        ) -> MergeEvent:
            from app.entity_resolution.merge_undo import MergeEvent

            return MergeEvent(
                merge_id="test-merge-id",
                kept_canonical_name="Priya Sharma",
                merged_canonical_name="ps2024",
                merge_confidence=0.95,
                resolution_stage="stage1",
                merged_at=__import__("datetime").datetime.now(
                    __import__("datetime").timezone.utc
                ),
                kept_aliases_before=[],
                merged_aliases_before=[],
            )

        import app.entity_resolution.merge_undo as merge_undo_mod

        monkeypatch.setattr(merge_undo_mod, "record_merge", mock_record_merge)
        event = UnifiedEvent.model_validate(_event_dict("hi", author="ps2024"))

        assert await _default_resolve_author(event) == "Priya Sharma"

    async def test_review_band_is_queued_and_the_handle_is_kept(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def resolver(*args: Any, **kwargs: Any) -> ResolutionResult:
            return ResolutionResult(
                name="Priya S.",
                decision=ResolutionDecision.REVIEW,
                confidence=0.7,
                matched_canonical_name="Priya Sharma",
            )

        enqueue = AsyncMock()
        monkeypatch.setattr(pipeline, "resolve_entity", resolver)
        monkeypatch.setattr(review_queue, "enqueue", enqueue)
        event = UnifiedEvent.model_validate(_event_dict("hi", author="Priya S."))

        assert await _default_resolve_author(event) == "Priya S."
        enqueue.assert_awaited_once()

    async def test_no_author_means_no_identity(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        called = False

        async def resolver(
            *args: Any, **kwargs: Any
        ) -> ResolutionResult:  # pragma: no cover
            nonlocal called
            called = True
            raise AssertionError("must not resolve without an author")

        monkeypatch.setattr(pipeline, "resolve_entity", resolver)
        event = UnifiedEvent.model_validate(_event_dict("hi", author=None))

        assert await _default_resolve_author(event) is None
        assert called is False


def _settings_with_external_llm(allow: bool) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(allow_external_llm_without_ollama=allow)


async def _process_real_stages(
    monkeypatch: pytest.MonkeyPatch,
    raw_id: str,
    *,
    allow_external: bool,
    level: PrivacyLevel = PrivacyLevel.INTERNAL_KNOWLEDGE,
) -> tuple[AsyncMock, AsyncMock]:
    """Run the real pipeline with only the graph stages faked."""

    classify = AsyncMock(
        return_value=Classification(MessageType.CONTEXT, 0.8, "rule_based")
    )
    write = AsyncMock(
        return_value=GraphWriteResult(
            external_id="ext-1",
            source_created=True,
            entity_canonical_name="Priya Sharma",
        )
    )
    resolve = AsyncMock(return_value="Priya Sharma")
    monkeypatch.setattr(pipeline, "_default_classify", classify)
    monkeypatch.setattr(pipeline, "_default_write", write)
    monkeypatch.setattr(pipeline, "_default_resolve_author", resolve)
    monkeypatch.setattr(pipeline, "classify_privacy", _classifier(level))
    monkeypatch.setattr(pipeline, "ollama_available", lambda: False)
    monkeypatch.setattr(
        pipeline,
        "get_settings",
        lambda: _settings_with_external_llm(allow_external),
    )
    await process_raw_event(raw_id)
    return classify, write


async def test_setting_lets_nvidia_run_when_ollama_is_down(
    _raw_events: FakeRawEventsCollection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ALLOW_EXTERNAL_LLM_WITHOUT_OLLAMA=true keeps the NVIDIA path."""

    raw_id = _seed(_raw_events, "we switched to jwt and redis for login")

    classify, write = await _process_real_stages(
        monkeypatch, raw_id, allow_external=True
    )

    assert classify.await_args is not None
    assert classify.await_args.kwargs["skip_llm"] is False
    assert write.await_args is not None
    assert write.await_args.kwargs["skip_llm"] is False


async def test_setting_off_still_skips_nvidia_when_ollama_is_down(
    _raw_events: FakeRawEventsCollection, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw_id = _seed(_raw_events, "we switched to jwt and redis for login")

    classify, write = await _process_real_stages(
        monkeypatch, raw_id, allow_external=False
    )

    assert classify.await_args is not None
    assert classify.await_args.kwargs["skip_llm"] is True
    assert write.await_args is not None
    assert write.await_args.kwargs["skip_llm"] is True


async def test_setting_does_not_send_sensitive_events_to_nvidia(
    _raw_events: FakeRawEventsCollection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The setting applies only to content the keyword check did not flag."""

    raw_id = _seed(_raw_events, "Priya's salary and performance review")

    _, write = await _process_real_stages(
        monkeypatch,
        raw_id,
        allow_external=True,
        level=PrivacyLevel.SENSITIVE_PERSONAL,
    )

    write.assert_not_awaited()
    assert _raw_events.docs[0]["processing_status"] == "excluded_private"


async def test_ollama_down_skips_external_calls_for_the_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = UnifiedEvent.model_validate(_event_dict("a private fact in prose"))
    classify = AsyncMock(
        return_value=Classification(MessageType.CONTEXT, 0.8, "rule_based")
    )
    write = AsyncMock(
        return_value=GraphWriteResult(
            external_id="slack:C1:1",
            source_created=True,
            entity_canonical_name="Priya Sharma",
        )
    )
    resolve = AsyncMock(return_value="Priya Sharma")
    monkeypatch.setattr(pipeline, "_default_classify", classify)
    monkeypatch.setattr(pipeline, "_default_write", write)
    monkeypatch.setattr(pipeline, "_default_resolve_author", resolve)

    await pipeline._run_stages(
        event, PrivacyLevel.INTERNAL_KNOWLEDGE, True, None, None, None
    )

    assert classify.await_args is not None
    assert classify.await_args.kwargs["skip_llm"] is True
    assert write.await_args is not None
    assert write.await_args.kwargs["skip_llm"] is True
    assert write.await_args.kwargs["privacy_level"] == "internal_knowledge"
