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

from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.shared.constants import EXPERTISE_SCORE_MAX
from app.shared.event_schema import SourceType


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
            "MERGE (s:Source {external_id: $external_id}) "
            "ON CREATE SET s.source_type = $source_type, s.url = $url, "
            "    s.author_id = $author_id, s.content_preview = $content_preview, "
            "    s.ingested_at = datetime($ingested_at), "
            "    s.privacy_level = $privacy_level, "
            "    s.asserted_at = datetime($asserted_at), "
            "    s.asserted_choice = $asserted_choice, "
            "    s.asserted_owner = $asserted_owner "
            "ON MATCH SET s.content_preview = $content_preview, "
            "    s.privacy_level = $privacy_level",
            external_id=external_id,
            source_type=str(source_type),
            url=url,
            author_id=author_id,
            content_preview=content_preview,
            ingested_at=ingested_at.isoformat(),
            privacy_level=privacy_level,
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
            "    e.valid_from = datetime($now) "
            "SET e.last_active_at = datetime($now), "
            "    e.known_aliases = "
            "      CASE WHEN $alias IS NULL OR $alias IN coalesce(e.known_aliases, []) "
            "           THEN coalesce(e.known_aliases, []) "
            "           ELSE coalesce(e.known_aliases, []) + $alias END",
            canonical_name=canonical_name,
            primary_source=primary_source,
            now=now.isoformat(),
            alias=alias,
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
            "    c.source_count = 0, c.contradiction_count = 0 "
            "SET c.last_confirmed_at = datetime($now), "
            "    c.aliases = "
            "      CASE WHEN $alias IS NULL OR $alias IN coalesce(c.aliases, []) "
            "           THEN coalesce(c.aliases, []) "
            "           ELSE coalesce(c.aliases, []) + $alias END",
            name=name,
            now=now.isoformat(),
            alias=alias,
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
            "    d.superseded_by = NULL, "
            "    d.valid_from = datetime($decided_at), d.valid_until = NULL "
            "RETURN d.uid AS id",
            uid=uid or uuid4().hex,
            statement=statement,
            decided_by=decided_by,
            source_url=source_url,
            decided_at=decided_at.isoformat(),
            status=status,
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
    driver: AsyncDriver | None = None,
) -> str:
    """Question node for an unanswered QUESTION, aggregated by text.

    Blueprint says a Question is created "when classified as QUESTION and no
    SOLUTION linked in the same thread within 24 hours". Phase 6 has no
    thread-answer linking yet (ANSWERS is Phase 9's gap detection), so the
    question is created immediately with answered=false; the 24-hour rule is
    enforced when ANSWERS linking exists.

    Blueprint 2.3 also requires the repeat count (`ask_count`) that /gaps
    reads, and CREATE with a fixed 1 never raised it. The MERGE on `text`
    counts distinct sources that ask the same question: a redelivered source
    does not count twice (retry idempotency), and a second source asking the
    same text raises ask_count to 2.

    Returns the Question's `uid` for the same reason `create_decision` does:
    elementId is Neo4j 5-only and id() is reusable.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MERGE (q:Question {text: $text}) "
            "ON CREATE SET q.uid = $uid, q.asked_by = $asked_by, "
            "    q.asked_at = datetime($asked_at), q.answered = false, "
            "    q.answer_source_id = NULL, q.ask_count = 1, "
            "    q.asked_source_ids = [$source] "
            "ON MATCH SET "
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
        )
        record = await result.single()

    if record is None:  # pragma: no cover
        raise RuntimeError("Question node was not created")
    return str(record["id"])
