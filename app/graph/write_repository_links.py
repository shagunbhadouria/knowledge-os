"""Neo4j link writes for the temporal graph."""

from __future__ import annotations

from datetime import datetime

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.shared.constants import EXPERTISE_SCORE_MAX
from app.shared.event_schema import SourceType


async def link_authored(
    *,
    entity: str,
    external_id: str,
    source_type: SourceType,
    authored_at: datetime,
    driver: AsyncDriver | None = None,
) -> None:
    """AUTHORED Entity -> Source."""

    driver = driver or get_driver()
    async with driver.session() as session:
        await session.run(
            "MATCH (e:Entity {canonical_name: $entity}) "
            "MATCH (s:Source {external_id: $external_id}) "
            "MERGE (e)-[r:AUTHORED]->(s) "
            "ON CREATE SET r.authored_at = datetime($authored_at), "
            "    r.source_type = $source_type",
            entity=entity,
            external_id=external_id,
            source_type=str(source_type),
            authored_at=authored_at.isoformat(),
        )


async def increment_expertise(
    *,
    entity: str,
    concept_name: str,
    delta: float,
    now: datetime,
    driver: AsyncDriver | None = None,
) -> None:
    """EXPERTISE_IN Entity -> Concept, atomic.

    `+=` under a MERGE is a single write-locked operation in Neo4j, so two
    workers crediting the same person concurrently cannot lose a
    contribution (the multi-worker decision).
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        await session.run(
            "MATCH (e:Entity {canonical_name: $entity}) "
            "MATCH (c:Concept {name: $concept_name}) "
            "MERGE (e)-[r:EXPERTISE_IN]->(c) "
            "ON CREATE SET r.contribution_score = 0.0, "
            "    r.contribution_count = 0, "
            "    r.last_contribution_at = datetime($now) "
            "SET r.contribution_score = "
            "      CASE WHEN coalesce(r.contribution_score, 0.0) + $delta > $max "
            "           THEN $max "
            "           ELSE coalesce(r.contribution_score, 0.0) + $delta END, "
            "    r.contribution_count = coalesce(r.contribution_count, 0) + 1, "
            "    r.last_contribution_at = datetime($now)",
            entity=entity,
            concept_name=concept_name,
            delta=delta,
            now=now.isoformat(),
            max=EXPERTISE_SCORE_MAX,
        )
