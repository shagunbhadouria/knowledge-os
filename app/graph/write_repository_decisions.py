"""Neo4j writes for Decision and Question nodes (temporal graph).

Split from write_repository.py to keep each module under 300 lines. Values
are bound $parameters; labels are never interpolated from caller input.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from neo4j import AsyncDriver

from app.database.neo4j import get_driver


@dataclass(frozen=True)
class DecisionRecord:
    """An active Decision as reversal detection needs to see it.

    `decision_id` is the Decision's `uid` property, not Neo4j's internal
    element id: `elementId` does not exist in Neo4j 4.4 (the pinned
    server) and `id()` can be reused after deletes.
    """

    decision_id: str
    statement: str
    decided_at: datetime


async def decision_exists(uid: str, *, driver: AsyncDriver | None = None) -> bool:
    """True when a Decision with this uid is already in the graph.

    The writer derives the uid from the source event, so this is the
    retry check: an existing Decision means the decision step already ran
    and must not run its reversal logic a second time.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (d:Decision {uid: $uid}) RETURN count(d) > 0 AS exists",
            uid=uid,
        )
        record = await result.single()

    return bool(record and record["exists"])


async def create_decision(
    *,
    statement: str,
    decided_by: str,
    source_url: str | None,
    decided_at: datetime,
    status: str = "active",
    uid: str | None = None,
    unvetted: bool = False,
    driver: AsyncDriver | None = None,
) -> str:
    """Create a Decision node, or return the one with this `uid`.

    A Decision has no natural key (two identical statements at different
    times are two decisions), but a retry must not duplicate one. The writer
    passes a uid derived from the source event's external_id, so MERGE makes
    the retry converge on the same node; without a uid a fresh uuid4 is used
    and the call creates a new Decision as before.

    `uid` is an application-generated id, not Neo4j's internal element id:
    `elementId` is a Neo4j 5 function (absent in the pinned 4.4) and
    `id()` is documented as reusable after deletes, so neither is a safe
    identifier to store in `superseded_by` or return to callers. The
    uniqueness constraint that makes uid a key is in app/database/schema.py.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MERGE (d:Decision {uid: $uid}) "
            "ON CREATE SET d.statement = $statement, "
            "    d.decided_at = datetime($decided_at), "
            "    d.decided_by = $decided_by, d.source_url = $source_url, "
            "    d.status = $status, d.reversed_at = NULL, "
            "    d.superseded_by = NULL, d.unvetted = $unvetted, "
            "    d.valid_from = datetime($decided_at), d.valid_until = NULL "
            "RETURN d.uid AS id",
            uid=uid or uuid4().hex,
            statement=statement,
            decided_by=decided_by,
            source_url=source_url,
            decided_at=decided_at.isoformat(),
            status=status,
            unvetted=unvetted,
        )
        record = await result.single()

    if record is None:  # pragma: no cover - CREATE always returns a row
        raise RuntimeError("Decision node was not created")
    return str(record["id"])


async def link_decided(
    *,
    entity: str,
    decision_id: str,
    decided_at: datetime,
    confidence: float,
    driver: AsyncDriver | None = None,
) -> None:
    """DECIDED Entity -> Decision (Blueprint 2.3)."""

    driver = driver or get_driver()
    async with driver.session() as session:
        await session.run(
            "MATCH (e:Entity {canonical_name: $entity}) "
            "MATCH (d:Decision {uid: $decision_id}) "
            "MERGE (e)-[r:DECIDED]->(d) "
            "ON CREATE SET r.decided_at = datetime($decided_at), "
            "    r.confidence = $confidence",
            entity=entity,
            decision_id=decision_id,
            decided_at=decided_at.isoformat(),
            confidence=confidence,
        )


async def link_decision_caused_concepts(
    *,
    decision_id: str,
    concept_names: list[str],
    established_at: datetime,
    causal_evidence: str,
    confidence: float,
    driver: AsyncDriver | None = None,
) -> None:
    """CAUSED Decision -> Concept for every concept the decision touches.

    This is also what reversal detection searches, so a decision that is not
    linked to a concept can never be superseded — which is correct: reversal
    is defined relative to the knowledge it changes.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        await session.run(
            "MATCH (d:Decision {uid: $decision_id}) "
            "MATCH (c:Concept) WHERE c.name IN $concept_names "
            "MERGE (d)-[r:CAUSED]->(c) "
            "ON CREATE SET r.established_at = datetime($established_at), "
            "    r.causal_evidence = $causal_evidence, r.confidence = $confidence",
            decision_id=decision_id,
            concept_names=concept_names,
            established_at=established_at.isoformat(),
            causal_evidence=causal_evidence,
            confidence=confidence,
        )


async def active_decisions_for_concepts(
    concept_names: list[str], *, driver: AsyncDriver | None = None
) -> list[DecisionRecord]:
    """Active decisions touching any of these concepts, newest first."""

    if not concept_names:
        return []

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (d:Decision)-[:CAUSED]->(c:Concept) "
            "WHERE c.name IN $concept_names AND d.status = 'active' "
            "RETURN DISTINCT d.uid AS id, d.statement AS statement, "
            "       d.decided_at AS decided_at "
            "ORDER BY d.decided_at DESC",
            concept_names=concept_names,
        )
        records = await result.data()

    return [
        DecisionRecord(
            decision_id=str(record["id"]),
            statement=str(record["statement"]),
            decided_at=record["decided_at"].to_native(),
        )
        for record in records
    ]


async def supersede_decision(
    *,
    decision_id: str,
    new_decision_id: str,
    reversed_at: datetime,
    reason: str,
    driver: AsyncDriver | None = None,
) -> bool:
    """Set valid_until + status on the old Decision and link SUPERSEDES.

    The `AND d.valid_until IS NULL` guard makes this a compare-and-set: if a
    second worker already closed the same decision, this writes nothing and
    reports False instead of overwriting the recorded reversal time.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (old:Decision {uid: $decision_id}) "
            "  WHERE old.valid_until IS NULL "
            "MATCH (new:Decision {uid: $new_decision_id}) "
            "SET old.valid_until = datetime($reversed_at), "
            "    old.status = 'superseded', "
            "    old.reversed_at = datetime($reversed_at), "
            "    old.superseded_by = $new_decision_id "
            "MERGE (new)-[r:SUPERSEDES]->(old) "
            "ON CREATE SET r.superseded_at = datetime($reversed_at), "
            "    r.reason = $reason "
            "RETURN old.uid AS id",
            decision_id=decision_id,
            new_decision_id=new_decision_id,
            reversed_at=reversed_at.isoformat(),
            reason=reason,
        )
        record = await result.single()

    return record is not None


async def create_question(
    *,
    text: str,
    asked_by: str,
    asked_at: datetime,
    source_external_id: str,
    unvetted: bool = False,
    driver: AsyncDriver | None = None,
) -> str:
    """Create (or re-ask) a Question, counting distinct sources per text.

    Returns the Question's `uid`; elementId is Neo4j 5-only and id() is
    reusable. The 24-hour unanswered rule waits for ANSWERS linking.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MERGE (q:Question {text: $text}) "
            "ON CREATE SET q.uid = $uid, q.asked_by = $asked_by, "
            "    q.asked_at = datetime($asked_at), q.answered = false, "
            "    q.answer_source_id = NULL, q.ask_count = 1, "
            "    q.asked_source_ids = [$source], q.unvetted = $unvetted "
            "ON MATCH SET "
            "    q.unvetted = (coalesce(q.unvetted, false) AND $unvetted), "
            "    q.ask_count = CASE "
            "        WHEN $source IN coalesce(q.asked_source_ids, []) "
            "        THEN coalesce(q.ask_count, 1) "
            "        ELSE coalesce(q.ask_count, 1) + 1 END, "
            "    q.asked_source_ids = CASE "
            "        WHEN $source IN coalesce(q.asked_source_ids, []) "
            "        THEN coalesce(q.asked_source_ids, []) "
            "        ELSE coalesce(q.asked_source_ids, []) + $source END "
            "RETURN q.uid AS id",
            uid=uuid4().hex,
            text=text,
            asked_by=asked_by,
            asked_at=asked_at.isoformat(),
            source=source_external_id,
            unvetted=unvetted,
        )
        record = await result.single()

    if record is None:  # pragma: no cover
        raise RuntimeError("Question node was not created")
    return str(record["id"])
