"""Neo4j writes for the temporal graph (Blueprint 2.3, Phase 6b).

Rule R-48 layer 3: Cypher only, typed values in and primitives out, no
business decisions. "Is this message a reversal?" belongs in
app/graph/writer.py; "how do I set valid_until atomically" belongs here.

Rule R-54: every value is a bound $parameter. The only interpolated text is
a node label, and only through `NodeLabel`-style closed sets inside this
module (Concept/Entity/Source/Decision/Question), never from request input.

Idempotency (Phase 6 concurrency decision, logged in the CHANGELOG): every
create below is a MERGE on a natural key — Source.external_id,
Concept.name, Entity.canonical_name — so a redelivered event, or two
gunicorn workers processing different events for the same concept, converge
on one node instead of duplicating. EXPERTISE_IN uses an atomic `+=`, which
Neo4j executes under a write lock, so concurrent increments cannot lose a
contribution. There is no leader election and no single-writer process: the
per-event write is safe by construction, which is what allows every worker
to run a consumer.
"""

from __future__ import annotations

from datetime import datetime

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.shared.event_schema import SourceType

_UPSERT_SOURCE_CYPHER = (
    "MERGE (s:Source {external_id: $external_id}) "
    "ON CREATE SET s.source_type = $source_type, s.url = $url, "
    "    s.author_id = $author_id, s.content_preview = $content_preview, "
    "    s.ingested_at = datetime($ingested_at), "
    "    s.privacy_level = $privacy_level, "
    "    s.unvetted = $unvetted, "
    "    s.asserted_at = datetime($asserted_at), "
    "    s.asserted_choice = $asserted_choice, "
    "    s.asserted_owner = $asserted_owner "
    "ON MATCH SET s.content_preview = $content_preview, "
    "    s.privacy_level = $privacy_level, "
    "    s.unvetted = $unvetted"
)


async def upsert_source(
    *,
    external_id: str,
    source_type: SourceType,
    url: str | None,
    author_id: str,
    content_preview: str,
    ingested_at: datetime,
    privacy_level: str,
    asserted_at: datetime | None = None,
    asserted_choice: str | None = None,
    asserted_owner: str | None = None,
    unvetted: bool = False,
    driver: AsyncDriver | None = None,
) -> None:
    """Create or update the Source node for one ingested event.

    `ingested_at` is ON CREATE only: re-ingesting the same event must not
    rewrite the original ingestion time, which would corrupt every temporal
    query that uses it as the event time.

    `asserted_at`, `asserted_choice` and `asserted_owner` are Phase 6c's
    claim annotations (see app/graph/contradiction_repository.py for why a
    claim is a Source property rather than a node). They are ON CREATE too:
    the assertion belongs to the event, and a replay must not rewrite it.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        await session.run(
            _UPSERT_SOURCE_CYPHER,
            external_id=external_id,
            source_type=str(source_type),
            url=url,
            author_id=author_id,
            content_preview=content_preview,
            ingested_at=ingested_at.isoformat(),
            privacy_level=privacy_level,
            unvetted=unvetted,
            asserted_at=(asserted_at or ingested_at).isoformat(),
            asserted_choice=asserted_choice,
            asserted_owner=asserted_owner,
        )


async def upsert_entity(
    *,
    canonical_name: str,
    primary_source: str,
    now: datetime,
    alias: str | None = None,
    unvetted: bool = False,
    driver: AsyncDriver | None = None,
) -> None:
    """Create the Entity if absent, else update activity and aliases.

    `known_aliases` is unioned rather than `+=`-ed so re-ingesting the same
    event cannot grow the list with duplicates.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        await session.run(
            "MERGE (e:Entity {canonical_name: $canonical_name}) "
            "ON CREATE SET e.known_aliases = [], e.primary_source = $primary_source, "
            "    e.contribution_weight = 0.0, e.expertise_areas = [], "
            "    e.valid_from = datetime($now), e.unvetted = $unvetted "
            "SET e.last_active_at = datetime($now), "
            "    e.unvetted = (coalesce(e.unvetted, false) AND $unvetted), "
            "    e.known_aliases = "
            "      CASE WHEN $alias IS NULL OR $alias IN coalesce(e.known_aliases, []) "
            "           THEN coalesce(e.known_aliases, []) "
            "           ELSE coalesce(e.known_aliases, []) + $alias END",
            canonical_name=canonical_name,
            primary_source=primary_source,
            now=now.isoformat(),
            alias=alias,
            unvetted=unvetted,
        )


async def resolve_concept_name(
    name: str, *, driver: AsyncDriver | None = None
) -> str | None:
    """Find an existing Concept by exact case-insensitive name or alias.

    Decision (Phase 6b, Blueprint silent on "Concept resolution lookup"):
    concepts resolve by exact case-insensitive match only — no fuzzy
    matching. Fuzzy concept merging without the entity pipeline's confidence
    machinery would silently collapse "auth" into "authentication" and
    corrupt retrieval (Phase 7) with no review step. When nothing matches,
    the writer creates a new Concept and adds the observed surface form as
    an alias, which is the reversible half of the same problem.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (c:Concept) "
            "WHERE toLower(c.name) = toLower($name) "
            "   OR any(alias IN coalesce(c.aliases, []) "
            "          WHERE toLower(alias) = toLower($name)) "
            "RETURN c.name AS name ORDER BY c.name LIMIT 1",
            name=name,
        )
        record = await result.single()

    if record is None:
        return None
    return str(record["name"])


async def upsert_concept(
    name: str,
    *,
    now: datetime,
    alias: str | None = None,
    unvetted: bool = False,
    driver: AsyncDriver | None = None,
) -> None:
    """Create/refresh a Concept. source_count is incremented separately by
    `increment_concept_source_count`, once per Source, not once per mention."""

    driver = driver or get_driver()
    async with driver.session() as session:
        await session.run(
            "MERGE (c:Concept {name: $name}) "
            "ON CREATE SET c.aliases = [], c.valid_from = datetime($now), "
            "    c.valid_until = NULL, c.confidence_score = 0.5, "
            "    c.source_count = 0, c.contradiction_count = 0, "
            "    c.unvetted = $unvetted "
            "SET c.last_confirmed_at = datetime($now), "
            "    c.unvetted = (coalesce(c.unvetted, false) AND $unvetted), "
            "    c.aliases = "
            "      CASE WHEN $alias IS NULL OR $alias IN coalesce(c.aliases, []) "
            "           THEN coalesce(c.aliases, []) "
            "           ELSE coalesce(c.aliases, []) + $alias END",
            name=name,
            now=now.isoformat(),
            alias=alias,
            unvetted=unvetted,
        )


async def increment_concept_source_count(
    name: str, *, driver: AsyncDriver | None = None
) -> None:
    """`source_count` is how many Sources mention the concept; incrementing
    on a MERGE'd MENTIONED_IN would double-count a redelivered event, so it
    is incremented only when the relationship is newly created."""

    driver = driver or get_driver()
    async with driver.session() as session:
        await session.run(
            "MATCH (c:Concept {name: $name}) "
            "SET c.source_count = coalesce(c.source_count, 0) + 1",
            name=name,
        )


async def link_mentioned_in(
    *,
    concept_name: str,
    external_id: str,
    relevance_score: float,
    now: datetime,
    driver: AsyncDriver | None = None,
) -> bool:
    """MENTIONED_IN Concept -> Source. Returns True when the relationship
    was newly created, so the caller increments source_count exactly once."""

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (c:Concept {name: $concept_name}) "
            "MATCH (s:Source {external_id: $external_id}) "
            "MERGE (c)-[r:MENTIONED_IN]->(s) "
            "ON CREATE SET r.relevance_score = $relevance_score, "
            "    r.mention_count = 1, r.first_mentioned_at = datetime($now) "
            "ON MATCH SET r.mention_count = coalesce(r.mention_count, 1) + 1 "
            "RETURN r.mention_count AS mention_count",
            concept_name=concept_name,
            external_id=external_id,
            relevance_score=relevance_score,
            now=now.isoformat(),
        )
        record = await result.single()

    # mention_count == 1 can only come from the ON CREATE branch above for a
    # brand-new relationship (ON MATCH always increments past 1).
    return bool(record and record["mention_count"] == 1)


from app.graph.write_repository_links import (  # noqa: E402
    increment_expertise as increment_expertise,
)
from app.graph.write_repository_links import (  # noqa: E402
    link_authored as link_authored,
)

__all__ = [
    "DecisionRecord",
    "active_decisions_for_concepts",
    "create_decision",
    "create_question",
    "decision_exists",
    "increment_expertise",
    "link_authored",
    "link_decided",
    "link_decision_caused_concepts",
    "supersede_decision",
]
from app.graph.write_repository_decisions import (  # noqa: E402
    DecisionRecord,
    active_decisions_for_concepts,
    create_decision,
    create_question,
    decision_exists,
    link_decided,
    link_decision_caused_concepts,
    supersede_decision,
)
