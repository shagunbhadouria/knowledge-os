"""Tests for reversible merges.

MongoDB and Neo4j are both mocked: the point of these tests is the
*ordering* contract ("record first, then apply") and the restore values, not
the drivers. The real graph behaviour is covered by the Phase 6 integration
tests (tests/test_phase6_integration_graph.py), which need your Docker stack.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from neo4j import AsyncDriver

from app.entity_resolution import merge_repository, merge_undo, repository
from app.entity_resolution.merge_repository import MergeTarget
from app.entity_resolution.merge_undo import MergeEvent, record_merge, undo_merge
from app.shared.errors import NotFoundError


class _FakeCollection:
    """Minimal async stand-in for a Motor collection."""

    def __init__(self, document: dict[str, Any] | None = None) -> None:
        self.document = document
        self.insert_one = AsyncMock()
        self.update_one = AsyncMock()
        self.find_one = AsyncMock(return_value=document)


def _existing_merges(document: dict[str, Any] | None) -> _FakeCollection:
    return _FakeCollection(document)


class TestRecordMerge:
    async def test_records_before_touching_the_graph(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        order: list[str] = []
        collection = _FakeCollection()
        collection.insert_one.side_effect = lambda *_: order.append("mongo")

        async def snapshot(
            canonical_name: str, *, driver: AsyncDriver | None = None
        ) -> MergeTarget:
            return MergeTarget(canonical_name=canonical_name, known_aliases=[])

        async def merge(
            kept: str,
            merged: str,
            *,
            merge_confidence: float,
            resolution_stage: str,
            driver: AsyncDriver | None = None,
        ) -> None:
            order.append("neo4j")

        async def restore(
            canonical_name: str,
            known_aliases: list[str],
            *,
            driver: AsyncDriver | None = None,
        ) -> None:
            order.append("aliases")

        monkeypatch.setattr(
            merge_undo, "get_entity_merges_collection", lambda: collection
        )
        monkeypatch.setattr(merge_repository, "get_entity_snapshot", snapshot)
        monkeypatch.setattr(repository, "merge_entities", merge)
        monkeypatch.setattr(merge_repository, "restore_known_aliases", restore)

        event = await record_merge(
            "Priya Sharma", "ps2024", merge_confidence=0.91, resolution_stage="stage3"
        )

        assert event.kept_canonical_name == "Priya Sharma"
        assert event.merged_canonical_name == "ps2024"
        assert order == ["mongo", "neo4j", "aliases"]

    async def test_stores_snapshots_for_undo(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        collection = _FakeCollection()

        async def snapshot(
            canonical_name: str, *, driver: AsyncDriver | None = None
        ) -> MergeTarget:
            aliases = {"Priya Sharma": ["Priya S."], "ps2024": ["priya_sharma"]}
            return MergeTarget(
                canonical_name=canonical_name, known_aliases=aliases[canonical_name]
            )

        async def noop_merge(*args: object, **kwargs: object) -> None:
            return None

        async def noop_restore(*args: object, **kwargs: object) -> None:
            return None

        monkeypatch.setattr(
            merge_undo, "get_entity_merges_collection", lambda: collection
        )
        monkeypatch.setattr(merge_repository, "get_entity_snapshot", snapshot)
        monkeypatch.setattr(repository, "merge_entities", noop_merge)
        monkeypatch.setattr(merge_repository, "restore_known_aliases", noop_restore)

        await record_merge(
            "Priya Sharma", "ps2024", merge_confidence=0.9, resolution_stage="stage3"
        )

        call = collection.insert_one.await_args
        assert call is not None
        document = call.args[0]
        assert document["kept_aliases_before"] == ["Priya S."]
        assert document["merged_aliases_before"] == ["priya_sharma"]
        assert document["undone_at"] is None
        assert document["merge_confidence"] == 0.9

    async def test_missing_entity_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def snapshot(
            canonical_name: str, *, driver: AsyncDriver | None = None
        ) -> MergeTarget | None:
            return None

        monkeypatch.setattr(merge_repository, "get_entity_snapshot", snapshot)

        with pytest.raises(NotFoundError):
            await record_merge(
                "Ghost", "ps2024", merge_confidence=0.9, resolution_stage="stage3"
            )

    async def test_cannot_merge_entity_with_itself(self) -> None:
        with pytest.raises(ValueError, match="with itself"):
            await record_merge(
                "Priya Sharma",
                "priya sharma",
                merge_confidence=0.9,
                resolution_stage="stage1",
            )


def _merge_document(*, undone: bool = False) -> dict[str, Any]:
    return {
        "merge_id": "merge-1",
        "kept_canonical_name": "Priya Sharma",
        "merged_canonical_name": "ps2024",
        "merge_confidence": 0.91,
        "resolution_stage": "stage3",
        "merged_at": datetime(2026, 1, 1, tzinfo=UTC),
        "kept_aliases_before": ["Priya S."],
        "merged_aliases_before": [],
        "undone_at": datetime(2026, 1, 2, tzinfo=UTC) if undone else None,
    }


class TestUndoMerge:
    async def test_deletes_relationship_and_restores_aliases(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        collection = _existing_merges(_merge_document())
        calls: list[tuple[str, object]] = []

        async def delete_alias_of(
            merged: str, kept: str, *, driver: AsyncDriver | None = None
        ) -> bool:
            calls.append(("delete", (merged, kept)))
            return True

        async def restore(
            canonical_name: str,
            known_aliases: list[str],
            *,
            driver: AsyncDriver | None = None,
        ) -> None:
            calls.append(("restore", (canonical_name, known_aliases)))

        monkeypatch.setattr(
            merge_undo, "get_entity_merges_collection", lambda: collection
        )
        monkeypatch.setattr(merge_repository, "delete_alias_of", delete_alias_of)
        monkeypatch.setattr(merge_repository, "restore_known_aliases", restore)

        event = await undo_merge("merge-1")

        assert event.undone_at is not None
        assert calls == [
            ("delete", ("ps2024", "Priya Sharma")),
            ("restore", ("Priya Sharma", ["Priya S."])),
        ]
        collection.update_one.assert_awaited_once()
        update_call = collection.update_one.await_args
        assert update_call is not None
        update = update_call.args
        assert update[0] == {"merge_id": "merge-1"}
        assert "undone_at" in update[1]["$set"]

    async def test_undo_is_idempotent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        collection = _existing_merges(_merge_document(undone=True))
        delete_alias_of = AsyncMock(return_value=True)
        restore = AsyncMock()

        monkeypatch.setattr(
            merge_undo, "get_entity_merges_collection", lambda: collection
        )
        monkeypatch.setattr(merge_repository, "delete_alias_of", delete_alias_of)
        monkeypatch.setattr(merge_repository, "restore_known_aliases", restore)

        event = await undo_merge("merge-1")

        assert event.undone_at is not None
        delete_alias_of.assert_not_awaited()
        restore.assert_not_awaited()
        collection.update_one.assert_not_awaited()

    async def test_unknown_merge_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            merge_undo, "get_entity_merges_collection", lambda: _existing_merges(None)
        )

        with pytest.raises(NotFoundError):
            await undo_merge("nope")


class TestMergeEventModel:
    def test_from_document_round_trips(self) -> None:
        event = MergeEvent.from_document(_merge_document())

        assert event.merge_id == "merge-1"
        assert event.kept_aliases_before == ["Priya S."]
        assert event.undone_at is None
