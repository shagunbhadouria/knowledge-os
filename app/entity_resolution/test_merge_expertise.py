"""Merging two entities combines their expertise scores; undo restores them."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.entity_resolution import merge_repository, merge_undo, repository
from app.entity_resolution.merge_repository import ExpertiseRecord, MergeTarget
from app.entity_resolution.merge_undo import record_merge, undo_merge


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []

    async def insert_one(self, doc: dict[str, Any]) -> None:
        self.docs.append(dict(doc))

    async def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        for doc in self.docs:
            if doc.get("merge_id") == query.get("merge_id"):
                return dict(doc)
        return None

    async def update_one(self, query: dict[str, Any], update: dict[str, Any]) -> None:
        for doc in self.docs:
            if doc.get("merge_id") == query.get("merge_id"):
                doc.update(update["$set"])


async def test_merge_combines_expertise_and_undo_restores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    collection = _FakeCollection()
    aliases = {
        "Priya Sharma": ["Priya S."],
        "ps2024": ["priya_sharma"],
    }
    expertise: dict[str, list[ExpertiseRecord]] = {
        "Priya Sharma": [
            ExpertiseRecord(concept="X", score=2.0, count=5),
            ExpertiseRecord(concept="Y", score=0.5, count=1),
        ],
        "ps2024": [
            ExpertiseRecord(concept="X", score=1.0, count=2),
            ExpertiseRecord(concept="Z", score=0.4, count=1),
        ],
    }

    async def snapshot(canonical_name: str, *, driver: Any = None) -> MergeTarget:
        return MergeTarget(
            canonical_name=canonical_name,
            known_aliases=list(aliases[canonical_name]),
            expertise=list(expertise.get(canonical_name, [])),
        )

    async def replace_expertise(
        canonical_name: str, records: list[ExpertiseRecord], *, driver: Any = None
    ) -> None:
        expertise[canonical_name] = list(records)

    async def noop(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(merge_undo, "get_entity_merges_collection", lambda: collection)
    monkeypatch.setattr(merge_repository, "get_entity_snapshot", snapshot)
    monkeypatch.setattr(merge_repository, "replace_entity_expertise", replace_expertise)
    monkeypatch.setattr(repository, "merge_entities", noop)
    monkeypatch.setattr(merge_repository, "restore_known_aliases", noop)
    monkeypatch.setattr(
        merge_repository, "delete_alias_of", AsyncMock(return_value=True)
    )

    event = await record_merge(
        "Priya Sharma", "ps2024", merge_confidence=0.9, resolution_stage="stage3"
    )

    combined = {r.concept: (r.score, r.count) for r in expertise["Priya Sharma"]}
    assert combined == {"X": (3.0, 7), "Y": (0.5, 1), "Z": (0.4, 1)}
    assert expertise["ps2024"] == []

    await undo_merge(event.merge_id)

    before_kept = {r.concept: (r.score, r.count) for r in expertise["Priya Sharma"]}
    before_merged = {r.concept: (r.score, r.count) for r in expertise["ps2024"]}
    assert before_kept == {"X": (2.0, 5), "Y": (0.5, 1)}
    assert before_merged == {"X": (1.0, 2), "Z": (0.4, 1)}
