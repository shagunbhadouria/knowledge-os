"""Tests for app/ingestion/pipeline.py (real repository over the
in-memory fake; only the privacy classifier is patched)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from bson import ObjectId

from app.ingestion import pipeline
from app.ingestion.pipeline import ProcessingOutcome, process_raw_event
from app.ingestion.testing_support import FakeRawEventsCollection
from app.shared.errors import NotFoundError
from app.shared.event_schema import PrivacyLevel


def _seed(fake: FakeRawEventsCollection, content: str, status: str = "pending") -> str:
    object_id = ObjectId()
    fake.docs.append(
        {
            "_id": object_id,
            "external_id": f"ext-{object_id}",
            "processing_status": status,
            "privacy_level": "internal_knowledge",
            "error_message": None,
            "normalized_event": {"content": content},
        }
    )
    return str(object_id)


def _classifier(level: PrivacyLevel) -> AsyncMock:
    return AsyncMock(return_value=level)


async def test_private_content_is_excluded_and_level_recorded(
    _raw_events: FakeRawEventsCollection,
) -> None:
    raw_id = _seed(_raw_events, "HR thing")
    with patch.object(
        pipeline, "classify_privacy", _classifier(PrivacyLevel.HR_MATTER)
    ):
        outcome = await process_raw_event(raw_id)

    assert outcome is ProcessingOutcome.EXCLUDED_PRIVATE
    assert _raw_events.docs[0]["processing_status"] == "excluded_private"
    assert _raw_events.docs[0]["privacy_level"] == "hr_matter"


async def test_sensitive_personal_is_also_excluded(
    _raw_events: FakeRawEventsCollection,
) -> None:
    raw_id = _seed(_raw_events, "x")
    with patch.object(
        pipeline, "classify_privacy", _classifier(PrivacyLevel.SENSITIVE_PERSONAL)
    ):
        assert await process_raw_event(raw_id) is ProcessingOutcome.EXCLUDED_PRIVATE


@pytest.mark.parametrize(
    "level", [PrivacyLevel.PUBLIC_KNOWLEDGE, PrivacyLevel.INTERNAL_KNOWLEDGE]
)
async def test_public_and_internal_content_stays_pending_with_level(
    _raw_events: FakeRawEventsCollection, level: PrivacyLevel
) -> None:
    raw_id = _seed(_raw_events, "we chose JWT")
    with patch.object(pipeline, "classify_privacy", _classifier(level)):
        outcome = await process_raw_event(raw_id)

    assert outcome is ProcessingOutcome.CLASSIFIED
    # Not "processed": it has not reached the graph yet (Phase 6).
    assert _raw_events.docs[0]["processing_status"] == "pending"
    assert _raw_events.docs[0]["privacy_level"] == level.value


async def test_classifier_receives_the_normalised_content(
    _raw_events: FakeRawEventsCollection,
) -> None:
    raw_id = _seed(_raw_events, "exact content")
    mocked = _classifier(PrivacyLevel.INTERNAL_KNOWLEDGE)
    with patch.object(pipeline, "classify_privacy", mocked):
        await process_raw_event(raw_id)
    mocked.assert_awaited_once_with("exact content")


@pytest.mark.parametrize("status", ["processed", "excluded_private"])
async def test_already_finished_events_are_skipped_without_reclassifying(
    _raw_events: FakeRawEventsCollection, status: str
) -> None:
    raw_id = _seed(_raw_events, "x", status=status)
    mocked = _classifier(PrivacyLevel.INTERNAL_KNOWLEDGE)
    with patch.object(pipeline, "classify_privacy", mocked):
        outcome = await process_raw_event(raw_id)
    assert outcome is ProcessingOutcome.ALREADY_DONE
    mocked.assert_not_awaited()


async def test_processing_twice_gives_the_same_result(
    _raw_events: FakeRawEventsCollection,
) -> None:
    raw_id = _seed(_raw_events, "x")
    with patch.object(
        pipeline, "classify_privacy", _classifier(PrivacyLevel.HR_MATTER)
    ):
        first = await process_raw_event(raw_id)
        second = await process_raw_event(raw_id)
    assert first is ProcessingOutcome.EXCLUDED_PRIVATE
    assert second is ProcessingOutcome.ALREADY_DONE
    assert _raw_events.docs[0]["processing_status"] == "excluded_private"


async def test_missing_document_raises_not_found_and_invalid_id_too(
    _raw_events: FakeRawEventsCollection,
) -> None:
    with pytest.raises(NotFoundError):
        await process_raw_event(str(ObjectId()))
    with pytest.raises(NotFoundError):
        await process_raw_event("not-an-object-id")
