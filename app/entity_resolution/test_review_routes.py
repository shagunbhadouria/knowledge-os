"""Tests for the entity review-queue API (A4)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from app.auth.jwt_service import TokenPair, issue_token_pair
from app.entity_resolution import merge_undo, review_queue
from app.entity_resolution.merge_undo import MergeEvent
from app.entity_resolution.review_queue import ReviewItem
from app.shared.constants import (
    ENTITY_REVIEW_QUEUE_STATUS_MERGED,
    ENTITY_REVIEW_QUEUE_STATUS_PENDING,
    ENTITY_REVIEW_QUEUE_STATUS_REJECTED,
)
from app.testing_support import api_client

PAIR_KEY = "priya s|priya sharma"
ENCODED_KEY = "priya%20s%7Cpriya%20sharma"


def _item(
    *, status: str = ENTITY_REVIEW_QUEUE_STATUS_PENDING, merge_id: str | None = None
) -> ReviewItem:
    return ReviewItem(
        pair_key=PAIR_KEY,
        incoming_name="Priya S.",
        candidate_canonical_name="Priya Sharma",
        confidence=0.71,
        lexical=0.47,
        semantic=0.93,
        graph=0.0,
        deciding_stage="none",
        status=status,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        resolved_at=None,
        resolution_note=None,
        merge_id=merge_id,
    )


def _merge_event(*, undone: bool = False) -> MergeEvent:
    return MergeEvent(
        merge_id="merge-1",
        kept_canonical_name="Priya Sharma",
        merged_canonical_name="Priya S.",
        merge_confidence=0.71,
        resolution_stage="none",
        merged_at=datetime(2026, 1, 2, tzinfo=UTC),
        kept_aliases_before=["ps2024"],
        merged_aliases_before=[],
        undone_at=datetime(2026, 1, 3, tzinfo=UTC) if undone else None,
    )


@pytest.fixture
async def _auth_headers(_fake_redis: None) -> dict[str, str]:
    pair: TokenPair = await issue_token_pair("user-1", "default", "a@b.com")
    return {"Authorization": f"Bearer {pair.access_token}"}


async def test_review_list_requires_auth() -> None:
    async with api_client() as client:
        response = await client.get("/api/v1/entities/review")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


async def test_review_list_returns_pending_items(
    _auth_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def list_pending(*, limit: int = 50) -> list[ReviewItem]:
        assert limit == 50
        return [_item()]

    monkeypatch.setattr(review_queue, "list_pending", list_pending)

    async with api_client() as client:
        response = await client.get("/api/v1/entities/review", headers=_auth_headers)

    assert response.status_code == 200
    items = response.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["pair_key"] == PAIR_KEY
    assert items[0]["incoming_name"] == "Priya S."
    assert items[0]["candidate_canonical_name"] == "Priya Sharma"
    assert items[0]["confidence"] == 0.71
    assert items[0]["status"] == "pending"


async def test_merge_performs_reversible_merge_and_resolves_item(
    _auth_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def get_item(key: str) -> ReviewItem:
        assert key == PAIR_KEY
        return _item()

    record_merge = AsyncMock(return_value=_merge_event())

    async def resolve_item(
        key: str, *, approve: bool, note: str | None = None, merge_id: str | None = None
    ) -> ReviewItem:
        assert (key, approve, note, merge_id) == (
            PAIR_KEY,
            True,
            "same person",
            "merge-1",
        )
        return replace(
            _item(status=ENTITY_REVIEW_QUEUE_STATUS_MERGED, merge_id="merge-1"),
            resolved_at=datetime(2026, 1, 2, tzinfo=UTC),
            resolution_note=note,
        )

    monkeypatch.setattr(review_queue, "get_item", get_item)
    monkeypatch.setattr(merge_undo, "record_merge", record_merge)
    monkeypatch.setattr(review_queue, "resolve_item", resolve_item)

    async with api_client() as client:
        response = await client.post(
            f"/api/v1/entities/review/{ENCODED_KEY}/merge",
            json={"note": "same person"},
            headers=_auth_headers,
        )

    assert response.status_code == 200
    call = record_merge.await_args
    assert call is not None
    assert call.kwargs == {
        "merge_confidence": 0.71,
        "resolution_stage": "none",
    }
    assert call.args == ("Priya Sharma", "Priya S.")
    data = response.json()["data"]
    assert data["merge_id"] == "merge-1"
    assert data["kept_canonical_name"] == "Priya Sharma"
    assert data["merged_canonical_name"] == "Priya S."
    assert data["item"]["status"] == "merged"
    assert data["item"]["resolution_note"] == "same person"


async def test_reject_marks_item_rejected(
    _auth_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def get_item(key: str) -> ReviewItem:
        assert key == PAIR_KEY
        return _item()

    resolve_item = AsyncMock(
        return_value=replace(
            _item(status=ENTITY_REVIEW_QUEUE_STATUS_REJECTED),
            resolution_note="different people",
        )
    )
    monkeypatch.setattr(review_queue, "get_item", get_item)
    monkeypatch.setattr(review_queue, "resolve_item", resolve_item)

    async with api_client() as client:
        response = await client.post(
            f"/api/v1/entities/review/{ENCODED_KEY}/reject",
            json={"note": "different people"},
            headers=_auth_headers,
        )

    assert response.status_code == 200
    resolve_item.assert_awaited_once_with(
        PAIR_KEY, approve=False, note="different people"
    )
    assert response.json()["data"]["item"]["status"] == "rejected"
    assert response.json()["data"]["item"]["resolution_note"] == "different people"


async def test_merge_unknown_item_returns_not_found(
    _auth_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def get_item(key: str) -> ReviewItem:
        from app.shared.errors import NotFoundError

        raise NotFoundError(f"Review item {key!r} does not exist.")

    monkeypatch.setattr(review_queue, "get_item", get_item)

    async with api_client() as client:
        response = await client.post(
            f"/api/v1/entities/review/{ENCODED_KEY}/merge",
            json={},
            headers=_auth_headers,
        )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_undo_merge_restores_review_item(
    _auth_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    undo_merge = AsyncMock(return_value=_merge_event(undone=True))
    reopen = AsyncMock()
    monkeypatch.setattr(merge_undo, "undo_merge", undo_merge)
    monkeypatch.setattr(review_queue, "reopen_for_merge", reopen)

    async with api_client() as client:
        response = await client.post(
            "/api/v1/entities/merges/merge-1/undo", headers=_auth_headers
        )

    assert response.status_code == 200
    undo_merge.assert_awaited_once_with("merge-1")
    reopen.assert_awaited_once_with("merge-1")
    data = response.json()["data"]
    assert data["merge_id"] == "merge-1"
    assert data["undone_at"] == "2026-01-03T00:00:00Z"
