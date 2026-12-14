"""Neo4j queries and writes for contradiction detection (Phase 6c).

Rule R-48 layer 3: Cypher and typed values only. The *decision* that two
claims contradict lives in app/graph/contradiction_detector.py.

Claim storage decision (Blueprint silent): an assertion is a property of the
Source that made it — `asserted_choice`, `asserted_owner`, `asserted_at` —
not a node. That keeps the schema in Blueprint 2.3 intact (no invented
Contradiction-adjacent node), makes "which source claimed what" a single
lookup, and means a contradiction can always cite the two Sources that
disagree, which is what makes it reviewable.

Contradiction nodes are MERGE'd on a deterministic `contradiction_key`
(type + sources), so re-ingesting an event cannot manufacture a second
identical conflict. Concept names are deliberately NOT in the key: the
extractor may name a different (but valid) concept set on a replay, and a
conflict is between sources, not between words. `CONTRADICTS` is written
Contradiction -> Concept (the Blueprint allows either direction; one
direction is chosen so every query has a single direction to traverse).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime

from neo4j import AsyncDriver

from app.database.neo4j import get_driver


@dataclass(frozen=True)
class SourceClaim:
    """One source's assertion about a concept."""

    external_id: str
    source_type: str
    value: str
    asserted_at: datetime


@dataclass(frozen=True)
class SupersededDecision:
    """A decision whose validity window has closed — used for temporal
    contradictions (a source asserting something the graph already retired).

    `decision_id` is the Decision's `uid` property (see
    app/graph/write_repository.py create_decision for why not elementId).
    """

    decision_id: str
    statement: str
    valid_until: datetime


@dataclass(frozen=True)
class ContradictionRecord:
    """A Contradiction node as it is identified from the outside.

    `contradiction_key` IS the identifier — the node is MERGE'd on it, so no
    separate element id is needed or returned.
    """

    contradiction_key: str
    created: bool


def contradiction_key(contradiction_type: str, source_ids: list[str]) -> str:
    """Stable identity for one conflict, independent of detection order
    and of which concepts the extractor happened to name."""

    payload = "|".join([contradiction_type, ",".join(sorted(source_ids))])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


async def conflicting_choice_sources(
    *,
    concept_name: str,
    choice: str,
    exclude_external_id: str,
    driver: AsyncDriver | None = None,
) -> list[SourceClaim]:
    """Other sources that assert a DIFFERENT choice for the same concept."""

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (:Concept {name: $concept_name})-[:MENTIONED_IN]->(s:Source) "
            "WHERE s.external_id <> $exclude_external_id "
            "  AND s.asserted_choice IS NOT NULL "
            "  AND toLower(s.asserted_choice) <> toLower($choice) "
            "RETURN s.external_id AS external_id, s.source_type AS source_type, "
            "       s.asserted_choice AS value, s.asserted_at AS asserted_at "
            "ORDER BY s.asserted_at DESC",
            concept_name=concept_name,
            choice=choice,
            exclude_external_id=exclude_external_id,
        )
        records = await result.data()

    return [
        SourceClaim(
            external_id=str(record["external_id"]),
            source_type=str(record["source_type"]),
            value=str(record["value"]),
            asserted_at=record["asserted_at"].to_native(),
        )
        for record in records
    ]


async def conflicting_owner_sources(
    *,
    concept_name: str,
    owner: str,
    exclude_external_id: str,
    source_type: str,
    driver: AsyncDriver | None = None,
) -> list[SourceClaim]:
    """Sources from a DIFFERENT source type claiming a different owner.

    Same-source disagreements are excluded on purpose: one team's own
    messages contradicting each other is a discussion, and the Blueprint
    names this type "cross_source_ownership" precisely because the signal is
    that two independent systems disagree.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (:Concept {name: $concept_name})-[:MENTIONED_IN]->(s:Source) "
            "WHERE s.external_id <> $exclude_external_id "
            "  AND s.asserted_owner IS NOT NULL "
            "  AND toLower(s.asserted_owner) <> toLower($owner) "
            "  AND s.source_type <> $source_type "
            "RETURN s.external_id AS external_id, s.source_type AS source_type, "
            "       s.asserted_owner AS value, s.asserted_at AS asserted_at "
            "ORDER BY s.asserted_at DESC",
            concept_name=concept_name,
            owner=owner,
            exclude_external_id=exclude_external_id,
            source_type=source_type,
        )
        records = await result.data()

    return [
        SourceClaim(
            external_id=str(record["external_id"]),
            source_type=str(record["source_type"]),
            value=str(record["value"]),
            asserted_at=record["asserted_at"].to_native(),
        )
        for record in records
    ]


async def retired_decisions_for_concept(
    *,
    concept_name: str,
    at: datetime,
    driver: AsyncDriver | None = None,
) -> list[SupersededDecision]:
    """Decisions on this concept that had already ended by `at`."""

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (d:Decision)-[:CAUSED]->(:Concept {name: $concept_name}) "
            "WHERE d.valid_until IS NOT NULL AND d.valid_until <= datetime($at) "
            "RETURN DISTINCT d.uid AS id, d.statement AS statement, "
            "       d.valid_until AS valid_until "
            "ORDER BY d.valid_until DESC",
            concept_name=concept_name,
            at=at.isoformat(),
        )
        records = await result.data()

    return [
        SupersededDecision(
            decision_id=str(record["id"]),
            statement=str(record["statement"]),
            valid_until=record["valid_until"].to_native(),
        )
        for record in records
    ]


async def record_contradiction(
    *,
    contradiction_type: str,
    description: str,
    concept_names: list[str],
    detected_at: datetime,
    key: str,
    driver: AsyncDriver | None = None,
) -> ContradictionRecord:
    """Create the Contradiction node and link it to every involved Concept."""

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MERGE (x:Contradiction {contradiction_key: $key}) "
            "ON CREATE SET x.type = $contradiction_type, "
            "    x.description = $description, "
            "    x.detected_at = datetime($detected_at), "
            "    x.resolved = false, x.resolution_notes = NULL, "
            "    x.fresh = true "
            "WITH x, coalesce(x.fresh, false) AS created "
            "REMOVE x.fresh "
            "RETURN x.contradiction_key AS id, created",
            key=key,
            contradiction_type=contradiction_type,
            description=description,
            detected_at=detected_at.isoformat(),
        )
        record = await result.single()

        await session.run(
            "MATCH (x:Contradiction {contradiction_key: $key}) "
            "MATCH (c:Concept) WHERE c.name IN $concept_names "
            "MERGE (x)-[r:CONTRADICTS]->(c) "
            "ON CREATE SET r.detected_at = datetime($detected_at), "
            "    r.contradiction_type = $contradiction_type",
            key=key,
            concept_names=concept_names,
            detected_at=detected_at.isoformat(),
            contradiction_type=contradiction_type,
        )

    if record is None:  # pragma: no cover - MERGE always returns a row
        raise RuntimeError("Contradiction node was not created")
    return ContradictionRecord(
        contradiction_key=str(record["id"]),
        created=bool(record["created"]),
    )


async def increment_concept_contradiction_count(
    concept_names: list[str], *, driver: AsyncDriver | None = None
) -> None:
    """Only called when a contradiction was newly created, so re-detecting
    the same conflict cannot inflate `contradiction_count` (which feeds the
    Phase 7 confidence penalty)."""

    if not concept_names:
        return
    driver = driver or get_driver()
    async with driver.session() as session:
        await session.run(
            "MATCH (c:Concept) WHERE c.name IN $concept_names "
            "SET c.contradiction_count = coalesce(c.contradiction_count, 0) + 1",
            concept_names=concept_names,
        )
