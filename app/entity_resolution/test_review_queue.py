"""Tests for the 0.60-0.85 review queue.

`find_one_and_update` with `upsert=True` is the whole idempotency story, so
it is what these tests check: same pair twice must hit the same document.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pymongo.errors import DuplicateKeyError

from app.entity_resolution import review_queue
from app.entity_resolution.resolver import (
    CandidateScore,
    DecidingStage,
    ResolutionDecision,
    ResolutionResult,
)
from app.entity_resolution.review_queue import (
    ReviewItem,
    enqueue,
    list_pending,
    pair_key,
    resolve_item,
)
from app.shared.constants import (
    ENTITY_REVIEW_QUEUE_STATUS_MERGED,
    ENTITY_REVIEW_QUEUE_STATUS_PENDING,
)
from app.shared.errors import NotFoundError


def _document(*, status: str = ENTITY_REVIEW_QUEUE_STATUS_PENDING) -> dict[str, Any]:
    return {
        "pair_key": "priya s|priya sharma",
        "incoming_name": "Priya S.",
        "candidate_canonical_name": "Priya Sharma",
        "confidence": 0.71,
        "lexical": 0.47,
        "semantic": 0.93,
        "graph": 0.0,
        "deciding_stage": "none",
        "status": status,
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "resolved_at": None,
        "resolution_note": None,
    }


class _Cursor:
    def __init__(self, documents: list[dict[str, Any]]) -> None:
        self._documents = documents

    def sort(self, *_args: object) -> _Cursor:
        return self

    def limit(self, _count: int) -> _Cursor:
        return self

    def __aiter__(self) -> _Cursor:
        self._iterator = iter(self._documents)
        return self

    async def __anext__(self) -> dict[str, Any]:
        try:
            return next(self._iterator)
        except StopIteration:
            raise StopAsyncIteration from None


class _FakeCollection:
    def __init__(self, documents: list[dict[str, Any]] | None = None) -> None:
        self.documents = documents or []
        self.find_one_and_update = AsyncMock(return_value=None)

    def find(self, _filter: dict[str, Any]) -> _Cursor:
        return _Cursor(self.documents)


def _review_result() -> ResolutionResult:
    return ResolutionResult(
        name="Priya S.",
        decision=ResolutionDecision.REVIEW,
        confidence=0.71,
        matched_canonical_name="Priya Sharma",
        candidates=[
            CandidateScore(
                canonical_name="Priya Sharma",
                lexical=0.47,
                semantic=0.93,
                graph=0.0,
                confidence=0.71,
                token_compatible=False,
                decision=ResolutionDecision.REVIEW,
                deciding_stage=DecidingStage.NONE,
            )
        ],
    )


class TestPairKey:
    def test_is_order_independent(self) -> None:
        assert pair_key("Priya S.", "Priya Sharma") == pair_key(
            "Priya Sharma", "Priya S."
        )

    def test_normalises_formatting(self) -> None:
        assert pair_key("priya.s", "PRIYA SHARMA") == pair_key(
            "Priya S", "priya sharma"
        )


class TestEnqueue:
    async def test_only_review_band_is_queued(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        collection = _FakeCollection()
        monkeypatch.setattr(
            review_queue, "get_entity_review_queue_collection", lambda: collection
        )

        auto = ResolutionResult(
            name="x", decision=ResolutionDecision.AUTO_MERGE, confidence=0.95
        )

        assert await enqueue(auto) is None
        collection.find_one_and_update.assert_not_awaited()

    async def test_upserts_on_pair_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        collection = _FakeCollection()
        collection.find_one_and_update = AsyncMock(return_value=_document())
        monkeypatch.setattr(
            review_queue, "get_entity_review_queue_collection", lambda: collection
        )

        item = await enqueue(_review_result())

        assert item is not None
        call = collection.find_one_and_update.await_args
        assert call is not None
        kwargs = call.kwargs
        assert kwargs["upsert"] is True
        assert call.args[0] == {"pair_key": "priya s|priya sharma"}
        update = call.args[1]
        assert update["$setOnInsert"]["status"] == ENTITY_REVIEW_QUEUE_STATUS_PENDING

    async def test_duplicate_key_race_retries_instead_of_failing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Two concurrent upserts of one pair: the unique pair_key index lets
        # exactly one insert through and the loser raises E11000. It must
        # retry (taking the update path), not surface an error.
        collection = _FakeCollection()
        collection.find_one_and_update = AsyncMock(
            side_effect=[DuplicateKeyError("E11000 duplicate key"), _document()]
        )
        monkeypatch.setattr(
            review_queue, "get_entity_review_queue_collection", lambda: collection
        )

        item = await enqueue(_review_result())

        assert item is not None
        assert item.pair_key == "priya s|priya sharma"
        assert collection.find_one_and_update.await_count == 2

    async def test_result_without_candidates_is_not_queued(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        collection = _FakeCollection()
        monkeypatch.setattr(
            review_queue, "get_entity_review_queue_collection", lambda: collection
        )
        empty = ResolutionResult(
            name="x", decision=ResolutionDecision.REVIEW, confidence=0.7
        )

        assert await enqueue(empty) is None


class TestListPending:
    async def test_returns_documents(self, monkeypatch: pytest.MonkeyPatch) -> None:
        collection = _FakeCollection([_document()])
        monkeypatch.setattr(
            review_queue, "get_entity_review_queue_collection", lambda: collection
        )

        items = await list_pending()

        assert len(items) == 1
        assert items[0].candidate_canonical_name == "Priya Sharma"


class TestResolveItem:
    async def test_approve_marks_merged(self, monkeypatch: pytest.MonkeyPatch) -> None:
        collection = _FakeCollection()
        collection.find_one_and_update = AsyncMock(
            return_value=_document(status=ENTITY_REVIEW_QUEUE_STATUS_MERGED)
        )
        monkeypatch.setattr(
            review_queue, "get_entity_review_queue_collection", lambda: collection
        )

        item = await resolve_item("k", approve=True, note="same person, confirmed")

        assert item.status == ENTITY_REVIEW_QUEUE_STATUS_MERGED
        call = collection.find_one_and_update.await_args
        assert call is not None
        update = call.args[1]["$set"]
        assert update["resolution_note"] == "same person, confirmed"

    async def test_unknown_item_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        collection = _FakeCollection()
        monkeypatch.setattr(
            review_queue, "get_entity_review_queue_collection", lambda: collection
        )

        with pytest.raises(NotFoundError):
            await resolve_item("missing", approve=False)


class TestReviewItemModel:
    def test_from_document_allows_null_semantic(self) -> None:
        document = _document()
        document["semantic"] = None

        item = ReviewItem.from_document(document)

        assert item.semantic is None
