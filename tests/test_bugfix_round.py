"""Regression tests for the four reported defects (written before fixes)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from app.agents.causal_inference_specialist import _compose_causal_answer
from app.database.seeds.data import DECISIONS, SOURCES
from app.entity_resolution.merge_undo import MergeEvent
from app.entity_resolution.review_queue import ReviewItem
from app.entity_resolution.routes import _item_out, _merge_out
from app.graph import repository
from app.graph.relationship_repository import list_experts_for_concept
from app.intelligence import community_verification
from app.shared.errors import UnauthorizedError

from tests.data.eval_corpus import EVENTS


class _Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def data(self) -> list[dict[str, Any]]:
        return self._rows

    async def single(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _Session:
    def __init__(self, results: list[list[dict[str, Any]]]) -> None:
        self._results = list(results)
        self.queries: list[str] = []

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def run(self, query: str, **kwargs: Any) -> _Rows:
        del kwargs
        self.queries.append(query)
        rows = self._results.pop(0) if self._results else []
        return _Rows(rows)


class _Driver:
    def __init__(self, results: list[list[dict[str, Any]]]) -> None:
        self.session_obj = _Session(results)

    def session(self) -> _Session:
        return self.session_obj


def _naive_review_item() -> ReviewItem:
    return ReviewItem(
        pair_key="priya s|priya sharma",
        incoming_name="Priya S.",
        candidate_canonical_name="Priya Sharma",
        confidence=0.71,
        lexical=0.47,
        semantic=0.93,
        graph=0.0,
        deciding_stage="none",
        status="pending",
        created_at=datetime(2026, 12, 25, 14, 56, 43, 19000),
        resolved_at=datetime(2026, 12, 26, 9, 0, 0),
    )


def test_review_timestamps_serialize_with_explicit_utc_offset() -> None:
    payload = _item_out(_naive_review_item()).model_dump(mode="json")

    assert payload["created_at"].endswith(("+00:00", "Z"))
    assert payload["resolved_at"].endswith(("+00:00", "Z"))


def test_merge_timestamps_serialize_with_explicit_utc_offset() -> None:
    event = MergeEvent(
        merge_id="merge-1",
        kept_canonical_name="Priya Sharma",
        merged_canonical_name="Priya S.",
        merge_confidence=0.71,
        resolution_stage="none",
        merged_at=datetime(2026, 12, 25, 14, 56, 43, 19000),
        kept_aliases_before=[],
        merged_aliases_before=[],
        undone_at=datetime(2026, 12, 26, 9, 0, 0),
    )

    payload = _merge_out(event).model_dump(mode="json")

    assert payload["merged_at"].endswith(("+00:00", "Z"))
    assert payload["undone_at"].endswith(("+00:00", "Z"))


def test_stored_naive_timestamps_are_normalized_to_utc() -> None:
    item = ReviewItem.from_document(
        {
            "pair_key": "k",
            "incoming_name": "A",
            "candidate_canonical_name": "B",
            "confidence": 0.7,
            "lexical": 0.5,
            "semantic": None,
            "graph": 0.0,
            "deciding_stage": "none",
            "status": "pending",
            "created_at": datetime(2026, 12, 25, 14, 56, 43, 19000),
        }
    )
    event = MergeEvent.from_document(
        {
            "merge_id": "m",
            "kept_canonical_name": "A",
            "merged_canonical_name": "B",
            "merge_confidence": 0.7,
            "resolution_stage": "none",
            "merged_at": "2026-12-25T14:56:43.019000",
            "kept_aliases_before": [],
            "merged_aliases_before": [],
            "undone_at": "2026-12-26T09:00:00",
        }
    )

    assert item.created_at.utcoffset() == timedelta(0)
    assert event.merged_at.utcoffset() == timedelta(0)
    assert event.undone_at is not None
    assert event.undone_at.utcoffset() == timedelta(0)


async def test_expert_query_follows_alias_of_and_sums_merged_scores() -> None:
    driver = _Driver(
        [
            [{"exists": 1}],
            [{"entity_name": "Priya Sharma", "contribution_score": 160.0}],
        ]
    )

    rows = await list_experts_for_concept("MongoDB", driver=driver)  # type: ignore[arg-type]

    assert rows == [{"entity_name": "Priya Sharma", "contribution_score": 160.0}]
    experts_query = driver.session_obj.queries[1]
    assert "ALIAS_OF" in experts_query
    assert "sum(r.contribution_score)" in experts_query


def test_alias_relationships_are_collapsed_at_read_time() -> None:
    from app.graph.relationship_repository import collapse_alias_relationships

    relationships = [
        {"source": "Priya S.", "target": "MongoDB", "type": "EXPERTISE_IN"},
        {"source": "Priya S.", "target": "source-1", "type": "AUTHORED"},
        {"source": "Priya S.", "target": "Priya Sharma", "type": "ALIAS_OF"},
        {"source": "Priya Sharma", "target": "MongoDB", "type": "EXPERTISE_IN"},
        {"source": "Priya S.", "target": "source-1", "type": "AUTHORED"},
    ]

    collapsed = collapse_alias_relationships(
        relationships, {"Priya S.": "Priya Sharma"}
    )

    assert collapsed == [
        {"source": "Priya Sharma", "target": "MongoDB", "type": "EXPERTISE_IN"},
        {"source": "Priya Sharma", "target": "source-1", "type": "AUTHORED"},
    ]


async def test_entity_count_and_entity_listing_exclude_aliases() -> None:
    driver = _Driver([[{"c": 1}] for _ in range(6)])
    await repository.get_node_counts_by_label(driver)  # type: ignore[arg-type]
    entity_count_query = next(
        query for query in driver.session_obj.queries if "MATCH (n:Entity)" in query
    )
    assert "ALIAS_OF" in entity_count_query

    listing_driver = _Driver(
        [
            [{"n": {"canonical_name": "Priya Sharma"}}],
            [{"c": 1}],
        ]
    )
    nodes, total = await repository.list_nodes_by_label(
        "Entity",
        driver=listing_driver,  # type: ignore[arg-type]
    )
    assert total == 1
    assert nodes == [{"canonical_name": "Priya Sharma"}]
    assert "ALIAS_OF" in listing_driver.session_obj.queries[0]


def test_stale_entity_activity_merges_alias_activity_into_root() -> None:
    from app.intelligence.entity_activity import merge_entity_activity

    old = datetime(2026, 1, 1, tzinfo=UTC)
    recent = datetime(2026, 12, 20, tzinfo=UTC)
    rows = [
        {"canonical_name": "Priya Sharma", "last_active_at": old},
        {"canonical_name": "Priya S.", "last_active_at": recent},
    ]

    merged = merge_entity_activity(rows, {"Priya S.": "Priya Sharma"})

    assert merged == [{"canonical_name": "Priya Sharma", "last_active_at": recent}]


async def test_approval_top3_collapses_aliases_and_accepts_linked_entity() -> None:
    driver = _Driver(
        [
            [
                {
                    "entity": "Priya Sharma",
                    "aliases": ["ps2024"],
                    "score": 220.0,
                }
            ]
        ]
    )
    claims = SimpleNamespace(user_id="google-sub-1", email="stranger@example.com")

    with (
        patch("app.database.neo4j.get_driver", return_value=driver),
        patch.object(
            community_verification,
            "find_user_name_by_google_sub",
            new=AsyncMock(return_value=""),
        ),
        patch.object(
            community_verification,
            "find_linked_entity_by_google_sub",
            new=AsyncMock(return_value="Priya Sharma"),
        ),
    ):
        await community_verification._enforce_top3(
            {"subject_entity_id": "Priya Sharma"}, claims
        )

    query = driver.session_obj.queries[0]
    assert "ALIAS_OF" in query
    assert "sum(r.contribution_score)" in query


async def test_approval_rejects_email_local_part_alias_alone() -> None:
    driver = _Driver(
        [
            [
                {
                    "entity": "Divya Rao",
                    "aliases": ["divya.rao"],
                    "score": 40.0,
                }
            ]
        ]
    )
    claims = SimpleNamespace(
        user_id="google-sub-2",
        email="divya.rao@company.com",
    )

    with (
        patch("app.database.neo4j.get_driver", return_value=driver),
        patch.object(
            community_verification,
            "find_user_name_by_google_sub",
            new=AsyncMock(return_value=""),
        ),
        patch.object(
            community_verification,
            "find_linked_entity_by_google_sub",
            new=AsyncMock(return_value=""),
        ),
        pytest.raises(UnauthorizedError),
    ):
        await community_verification._enforce_top3(
            {"subject_entity_id": "Priya Sharma"}, claims
        )


def test_seed_and_eval_fixture_have_no_github_example_urls() -> None:
    urls = [str(d.get("source_url") or "") for d in DECISIONS]
    urls += [str(s.get("url") or "") for s in SOURCES]
    urls += [str(e.url or "") for e in EVENTS]

    assert not any("github.com/example" in url for url in urls)


def test_causal_answer_omits_placeholder_source_url() -> None:
    statement = "Move from PostgreSQL to MongoDB for the events service"
    decision = {
        "uid": "uid-pg",
        "statement": statement,
        "decided_by": "Priya Sharma",
        "source_url": "https://github.com/example/omnirag/pull/147",
    }
    fused = [
        {
            "id": "source:seed-pr-147",
            "node_type": "Source",
            "text": "Switch events service from PostgreSQL to MongoDB",
            "properties": {
                "url": "https://github.com/example/omnirag/pull/147",
                "content_preview": "Switch events service from PostgreSQL to MongoDB",
            },
        }
    ]
    chain = {"decision": decision, "decision_statement": statement}

    answer, _ = _compose_causal_answer(chain, fused, "uid-pg")

    assert "github.com/example" not in answer
    assert "The cited source states:" in answer
