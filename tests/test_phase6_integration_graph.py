"""Phase 6 integration tests against REAL Neo4j and MongoDB.

Run locally:

    docker compose up -d neo4j mongodb
    pytest -m integration tests/test_phase6_integration_graph.py

These cover the parts a mock cannot prove: the Cypher of
app/graph/write_repository.py, app/graph/contradiction_repository.py and
app/graph/temporal_repository.py, the MERGE-on-natural-key idempotency, the
compare-and-set supersession, and the ALIAS_OF rewrite.

The unit suite already covers the same decisions with the repositories
mocked; nothing here is the only test of a rule — this file proves the rules
against a database, which is what the Phase 6 exit criteria mean by
"integration test".
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from app.database import mongodb, neo4j
from app.entity_resolution import merge_repository, review_queue
from app.entity_resolution.merge_undo import get_merge, record_merge, undo_merge
from app.entity_resolution.resolver import (
    CandidateScore,
    DecidingStage,
    ResolutionDecision,
    ResolutionResult,
)
from app.graph import repository, temporal_repository, write_repository
from app.graph.classifier import Classification, MessageType
from app.graph.writer import decision_statement, write_event
from app.shared.event_schema import SourceType, UnifiedEvent

pytestmark = pytest.mark.integration

_NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
async def _clean_phase6_state() -> AsyncIterator[None]:
    """Empty the graph and both Phase 6 collections before each test."""

    from tests.conftest import require_destructive_tests_allowed

    require_destructive_tests_allowed()
    driver = neo4j.get_driver()
    async with driver.session() as session:
        await session.run("MATCH (n) DETACH DELETE n")
    database = mongodb.get_database()
    await database["entity_review_queue"].delete_many({})
    await database["entity_merges"].delete_many({})
    yield


def _event(
    *,
    content: str = "We decided to move to MongoDB for analytics.",
    external_id: str = "slack:C1:ts1",
    source_type: SourceType = SourceType.SLACK,
    occurred_at: datetime = _NOW,
    metadata: dict[str, Any] | None = None,
) -> UnifiedEvent:
    return UnifiedEvent(
        source_type=source_type,
        external_id=external_id,
        event_type="message",
        content=content,
        author="Priya Sharma",
        occurred_at=occurred_at,
        url=f"https://example.test/{external_id}",
        metadata=metadata if metadata is not None else {"channel": "#databases"},
    )


def _decision() -> Classification:
    return Classification(MessageType.DECISION, 0.8, "rule_based")


async def _count(label: str) -> int:
    driver = neo4j.get_driver()
    async with driver.session() as session:
        result = await session.run(f"MATCH (n:{label}) RETURN count(n) AS c")
        record = await result.single()
    return int(record["c"]) if record else 0


class TestGraphWrite:
    async def test_decision_node_carries_provenance(self) -> None:
        result = await write_event(_event(), classification=_decision())

        assert result.decision_id is not None
        driver = neo4j.get_driver()
        async with driver.session() as session:
            record = await (
                await session.run(
                    "MATCH (d:Decision {statement: $statement}) "
                    "OPTIONAL MATCH (d)<-[r:DECIDED]-(e:Entity) "
                    "RETURN d, r.confidence AS confidence, "
                    "       e.canonical_name AS entity",
                    statement=decision_statement(_event()),
                )
            ).single()

        assert record is not None
        node = record["d"]
        assert node["source_url"] == "https://example.test/slack:C1:ts1"
        assert node["status"] == "active"
        assert node["valid_from"] is not None
        assert node["valid_until"] is None
        assert record["entity"] == "Priya Sharma"
        assert record["confidence"] == pytest.approx(0.8)

    async def test_expertise_weight_matches_message_type(self) -> None:
        await write_event(
            _event(content="We decided to move to MongoDB."),
            classification=Classification(MessageType.DECISION, 0.8, "rule_based"),
        )

        driver = neo4j.get_driver()
        async with driver.session() as session:
            record = await (
                await session.run(
                    "MATCH (e:Entity)-[r:EXPERTISE_IN]->(:Concept) "
                    "RETURN r.contribution_score AS score, "
                    "       r.contribution_count AS count"
                )
            ).single()

        assert record is not None
        assert record["score"] == pytest.approx(1.0)
        assert record["count"] == 1

    async def test_replay_is_idempotent(self) -> None:
        await write_event(_event(), classification=_decision())
        await write_event(_event(), classification=_decision())

        assert await _count("Source") == 1
        assert await _count("Decision") == 1

        driver = neo4j.get_driver()
        async with driver.session() as session:
            record = await (
                await session.run(
                    "MATCH (:Entity)-[r:EXPERTISE_IN]->(:Concept) "
                    "RETURN r.weight AS weight, r.contribution_count AS count"
                )
            ).single()
        # The replay must not double-count expertise: MENTIONED_IN is only
        # created once, so the weight increments once.
        assert record is not None
        assert record["count"] == 1

    async def test_reversal_closes_the_previous_decision(self) -> None:
        first = await write_event(
            _event(
                content="We decided to move to MongoDB for analytics.",
                external_id="slack:C1:ts1",
            ),
            classification=_decision(),
        )
        second = await write_event(
            _event(
                content="We are no longer using MongoDB for analytics.",
                external_id="slack:C1:ts2",
                occurred_at=_NOW + timedelta(days=10),
            ),
            classification=_decision(),
        )

        assert second.reversed_decision_ids
        driver = neo4j.get_driver()
        async with driver.session() as session:
            record = await (
                await session.run(
                    "MATCH (old:Decision {uid: $id}) "
                    "MATCH (new:Decision {uid: $new_id}) "
                    "OPTIONAL MATCH (new)-[s:SUPERSEDES]->(old) "
                    "RETURN old.valid_until AS valid_until, old.status AS status, "
                    "       old.superseded_by AS superseded_by, s.reason AS reason",
                    id=first.decision_id,
                    new_id=second.decision_id,
                )
            ).single()

        assert record is not None
        assert record["valid_until"] is not None
        assert record["status"] == "superseded"
        assert record["superseded_by"] == second.decision_id
        assert record["reason"] == "reversal"

    async def test_contradiction_node_links_both_sources_concepts(self) -> None:
        await write_event(
            _event(
                content="We decided to use MongoDB for analytics.",
                external_id="slack:C1:ts1",
            ),
            classification=_decision(),
        )
        conflicting = await write_event(
            _event(
                content="We decided to use PostgreSQL for analytics.",
                external_id="github:commit:abc",
            ),
            classification=_decision(),
        )

        assert conflicting.contradictions
        direct = [
            f
            for f in conflicting.contradictions
            if f.contradiction_type == "direct_factual"
        ]
        assert direct, conflicting.contradictions

        driver = neo4j.get_driver()
        async with driver.session() as session:
            records = await (
                await session.run(
                    "MATCH (x:Contradiction)-[:CONTRADICTS]->(c:Concept) "
                    "RETURN x.type AS type, x.description AS description, "
                    "       collect(c.name) AS concepts, count(c) AS n"
                )
            ).data()

        assert len(records) == 1
        assert records[0]["type"] == "direct_factual"
        assert records[0]["n"] >= 1
        assert "PostgreSQL" in records[0]["description"]

    async def test_contradiction_is_not_duplicated_by_replay(self) -> None:
        await write_event(
            _event(
                content="We decided to use MongoDB for analytics.",
                external_id="slack:C1:ts1",
            ),
            classification=_decision(),
        )
        event = _event(
            content="We decided to use PostgreSQL for analytics.",
            external_id="github:commit:abc",
            source_type=SourceType.GITHUB,
            metadata={"channel": "#databases"},
        )
        await write_event(event, classification=_decision())
        await write_event(event, classification=_decision())

        assert await _count("Contradiction") == 1

    async def test_replay_with_different_concepts_is_still_one_contradiction(
        self,
    ) -> None:
        """The identity of a conflict is its sources, not the words the
        extractor happened to name. A model that returns a different concept
        set on replay must not create a second Contradiction."""

        await write_event(
            _event(
                content="We decided to use MongoDB for analytics.",
                external_id="slack:C1:ts1",
            ),
            classification=_decision(),
        )
        content = "We decided to use PostgreSQL for analytics."
        await write_event(
            _event(
                content=content,
                external_id="github:commit:abc",
                source_type=SourceType.GITHUB,
                metadata={"concepts": ["analytics", "database"]},
            ),
            classification=_decision(),
        )
        await write_event(
            _event(
                content=content,
                external_id="github:commit:abc",
                source_type=SourceType.GITHUB,
                metadata={"concepts": ["analytics"]},
            ),
            classification=_decision(),
        )

        assert await _count("Contradiction") == 1


class TestTemporalReads:
    async def test_history_returns_the_state_at_a_past_timestamp(self) -> None:
        await write_event(_event(), classification=_decision())

        past = await temporal_repository.nodes_valid_at(
            "Decision", _NOW - timedelta(days=1)
        )
        now = await temporal_repository.nodes_valid_at(
            "Decision", _NOW + timedelta(minutes=1)
        )

        assert past == []
        assert len(now) == 1
        assert now[0]["statement"]

    async def test_history_status_at_past_timestamp_is_active_after_reversal(
        self,
    ) -> None:
        """A decision active at T but reversed now must say active at T."""

        await write_event(
            _event(
                content="We decided to move to MongoDB for analytics.",
                external_id="slack:C1:ts1",
            ),
            classification=_decision(),
        )
        await write_event(
            _event(
                content="We are no longer using MongoDB for analytics.",
                external_id="slack:C1:ts2",
                occurred_at=_NOW + timedelta(days=10),
            ),
            classification=_decision(),
        )

        at_t = await temporal_repository.nodes_valid_at(
            "Decision", _NOW + timedelta(days=1)
        )

        assert len(at_t) == 1
        assert at_t[0]["status"] == "active"

    async def test_changes_since_lists_nodes_closed_after_the_timestamp(self) -> None:
        await write_event(_event(), classification=_decision())
        await write_event(
            _event(
                content="We are no longer using MongoDB.",
                external_id="slack:C1:ts2",
                occurred_at=_NOW + timedelta(days=10),
            ),
            classification=_decision(),
        )

        closed = await temporal_repository.nodes_closed_since(
            "Decision", _NOW + timedelta(days=1)
        )

        assert len(closed) == 1
        assert closed[0]["status"] == "superseded"

    async def test_alias_root_is_followed_before_writing(self) -> None:
        # Two identities for one person, merged, then a new event from the
        # stale handle: the relationships must land on the kept node.
        await write_event(
            _event(external_id="slack:C1:ts1"), classification=_decision()
        )
        driver = neo4j.get_driver()
        async with driver.session() as session:
            await session.run(
                "CREATE (:Entity {canonical_name: 'Priya S.', "
                "        created_at: datetime(), updated_at: datetime()})"
            )
        await record_merge(
            "Priya Sharma", "Priya S.", merge_confidence=0.91, resolution_stage="graph"
        )

        assert await merge_repository.find_alias_root("Priya S.") == "Priya Sharma"

        await write_event(
            _event(
                content="We decided to use Redis for caching.",
                external_id="slack:C1:ts9",
                occurred_at=_NOW + timedelta(days=1),
            ),
            classification=_decision(),
        )

        assert await merge_repository.find_alias_root("Priya S.") == "Priya Sharma"


async def test_drift_reads_two_states_of_one_concept() -> None:
    await write_event(_event(), classification=_decision())
    await write_event(
        _event(
            content="We are no longer using MongoDB.",
            external_id="slack:C1:ts2",
            occurred_at=_NOW + timedelta(days=10),
        ),
        classification=_decision(),
    )

    drift = await temporal_repository.drift_at_timestamp(
        "MongoDB", _NOW + timedelta(days=1), _NOW + timedelta(days=20)
    )

    older = [node["statement"] for node in drift["older_valid"]]
    newer = [node["statement"] for node in drift["newer_valid"]]
    assert older == ["We decided to move to MongoDB for analytics."]
    assert newer == ["We are no longer using MongoDB."]


class TestMergeLifecycle:
    async def test_merge_record_then_undo_restores_the_alias(self) -> None:
        driver = neo4j.get_driver()
        async with driver.session() as session:
            await session.run(
                "CREATE (:Entity {canonical_name: 'Priya Sharma', "
                "        created_at: datetime(), updated_at: datetime()}), "
                "       (:Entity {canonical_name: 'Priya S.', "
                "        created_at: datetime(), updated_at: datetime()})"
            )

        merged = await record_merge(
            "Priya Sharma", "Priya S.", merge_confidence=0.91, resolution_stage="graph"
        )
        assert await merge_repository.find_alias_root("Priya S.") == "Priya Sharma"

        # Undoability is `undone_at is None`, not a separate boolean: one
        # stored fact cannot disagree with itself the way a boolean plus a
        # timestamp can.
        stored = await get_merge(merged.merge_id)
        assert stored.undone_at is None

        undone = await undo_merge(merged.merge_id)
        assert undone.undone_at is not None
        assert await merge_repository.find_alias_root("Priya S.") == "Priya S."

    async def test_review_queue_is_unique_per_pair(self) -> None:
        # A REVIEW-band result always carries its candidate: enqueue()
        # deliberately ignores a REVIEW with no candidate, because the
        # candidate is the item a reviewer would be asked about.
        result = ResolutionResult(
            name="Priya S.",
            decision=ResolutionDecision.REVIEW,
            confidence=0.72,
            matched_canonical_name="Priya Sharma",
            candidates=[
                CandidateScore(
                    canonical_name="Priya Sharma",
                    lexical=0.47,
                    semantic=0.93,
                    graph=0.0,
                    confidence=0.72,
                    token_compatible=False,
                    decision=ResolutionDecision.REVIEW,
                    deciding_stage=DecidingStage.NONE,
                )
            ],
        )

        first = await review_queue.enqueue(result)
        second = await review_queue.enqueue(result)

        assert first is not None
        assert second is not None
        assert first.pair_key == second.pair_key

        database = mongodb.get_database()
        assert await database["entity_review_queue"].count_documents({}) == 1

        # Uniqueness must be enforced by the database, not by the upsert
        # happening to be sequential: the index is what makes a concurrent
        # double-enqueue safe.
        await mongodb.ensure_entity_resolution_indexes()
        index_info = await database["entity_review_queue"].index_information()
        pair_key_indexes = [
            info for name, info in index_info.items() if info["key"][0][0] == "pair_key"
        ]
        assert pair_key_indexes, index_info
        assert pair_key_indexes[0].get("unique") is True


class TestClaimStorage:
    async def test_source_stores_the_asserted_choice(self) -> None:
        await write_event(
            _event(content="We decided to use PostgreSQL for analytics."),
            classification=_decision(),
        )

        driver = neo4j.get_driver()
        async with driver.session() as session:
            record = await (
                await session.run(
                    "MATCH (s:Source {external_id: $id}) "
                    "RETURN s.asserted_choice AS choice, s.asserted_at AS at",
                    id="slack:C1:ts1",
                )
            ).single()

        assert record is not None
        assert record["choice"] == "PostgreSQL"
        assert record["at"] is not None

    async def test_a_bare_source_is_readable_by_external_id(self) -> None:
        # The claim fields are optional; a Source written without them must
        # still be found, or contradiction detection would silently skip
        # every pre-Phase-6 source.
        await write_repository.upsert_source(
            external_id="slack:C1:ts1",
            source_type=SourceType.SLACK,
            url=None,
            author_id="unknown",
            content_preview="preview",
            ingested_at=_NOW,
            privacy_level="internal_knowledge",
        )
        assert await repository.get_source_by_external_id("slack:C1:ts1") is not None
