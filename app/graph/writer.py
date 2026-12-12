"""Resolved-event writer: one normalised event -> temporal graph updates.

Blueprint Phase 6: Concept, Entity, Decision, Source and Question nodes with
temporal windows, Decision provenance, weighted EXPERTISE_IN, and valid_until
on a superseded Decision. Concepts come from `event.metadata["concepts"]`,
else the source's own topical field (GitHub repo, Slack channel, file name) —
deterministic, never an invented keyword guess. Decision writes live in
decision_writer.py, embeddings in embedding_writer.py. Every write is
idempotent for one event, so any number of consumers can run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from neo4j import AsyncDriver

from app.entity_resolution import merge_repository
from app.graph import repository, write_repository
from app.graph.classifier import Classification, MessageType
from app.graph.contradiction_detector import (
    Claims,
    ContradictionFinding,
    detect_contradictions,
    extract_claims,
)
from app.graph.decision_writer import decision_statement, is_reversal, write_decision
from app.graph.embedding_writer import store_embedding
from app.shared.constants import (
    CONTENT_PREVIEW_CHARS,
    DECISION_STATEMENT_MAX_CHARS,
    EXPERTISE_WEIGHT_CONTEXT,
    EXPERTISE_WEIGHT_DECISION,
    EXPERTISE_WEIGHT_NOISE,
    EXPERTISE_WEIGHT_QUESTION,
    EXPERTISE_WEIGHT_SOLUTION,
)
from app.shared.event_schema import UnifiedEvent
from app.shared.logger import get_logger

logger = get_logger(__name__)

__all__ = [
    "GraphWriteResult",
    "decision_statement",
    "extract_concepts",
    "is_reversal",
    "neo4j_node_ids",
    "write_event",
]

_EXPERTISE_WEIGHTS: dict[MessageType, float] = {
    MessageType.DECISION: EXPERTISE_WEIGHT_DECISION,
    MessageType.SOLUTION: EXPERTISE_WEIGHT_SOLUTION,
    MessageType.CONTEXT: EXPERTISE_WEIGHT_CONTEXT,
    MessageType.QUESTION: EXPERTISE_WEIGHT_QUESTION,
    MessageType.NOISE: EXPERTISE_WEIGHT_NOISE,
}


@dataclass(frozen=True)
class GraphWriteResult:
    """What one event changed. `source_created` False means it was a replay."""

    external_id: str
    source_created: bool
    entity_canonical_name: str
    concept_names: list[str] = field(default_factory=list)
    decision_id: str | None = None
    reversed_decision_ids: list[str] = field(default_factory=list)
    question_id: str | None = None
    classification: Classification | None = None
    contradictions: list[ContradictionFinding] = field(default_factory=list)


def neo4j_node_ids(result: GraphWriteResult) -> list[str]:
    """Node identifiers one write created, for raw_events.neo4j_node_ids.

    Blueprint 2.7 step 12: "Mark processing_status processed, store
    neo4j_node_ids." Nothing stored them, so GET /ingest/status always
    reported neo4j_nodes_created 0. The `concept:{name}` prefix matches the
    embeddings collection, so an id traces back to both.
    """

    ids = [f"source:{result.external_id}"]
    ids += [f"concept:{name}" for name in result.concept_names]
    if result.entity_canonical_name:
        ids.append(f"entity:{result.entity_canonical_name}")
    if result.decision_id:
        ids.append(f"decision:{result.decision_id}")
    if result.question_id:
        ids.append(f"question:{result.question_id}")
    return ids


def extract_concepts(event: UnifiedEvent) -> list[str]:
    """Concepts this event is about, deduplicated, order preserved."""

    explicit = event.metadata.get("concepts")
    if isinstance(explicit, list):
        names = [str(item).strip() for item in explicit]
        unique = [
            name
            for index, name in enumerate(names)
            if name and name not in names[:index]
        ]
        if unique:
            return unique

    for key in ("repo", "channel", "file_name"):
        value = event.metadata.get(key)
        if isinstance(value, str) and value.strip():
            return [value.strip()]
    return []


async def _write_entity_and_source(
    event: UnifiedEvent,
    root: str,
    privacy_level: str,
    claims: Claims,
    now: datetime,
    driver: AsyncDriver | None,
) -> None:
    """Entity, Source and the AUTHORED edge for one event.

    `privacy_level` is the privacy classifier's decision for this event
    (Blueprint 2.6/5.1). It used to be the literal "internal_knowledge", so
    every Source claimed the same level whatever was ingested.
    """

    await write_repository.upsert_entity(
        canonical_name=root,
        primary_source=str(event.source_type),
        now=now,
        alias=event.author if event.author and event.author != root else None,
        driver=driver,
    )
    await write_repository.upsert_source(
        external_id=event.external_id,
        source_type=event.source_type,
        url=event.url,
        author_id=root,
        content_preview=event.content[:CONTENT_PREVIEW_CHARS],
        ingested_at=now,
        privacy_level=privacy_level,
        asserted_at=event.occurred_at,
        asserted_choice=claims.choice or claims.negated_choice,
        asserted_owner=claims.owner,
        driver=driver,
    )
    await write_repository.link_authored(
        entity=root,
        external_id=event.external_id,
        source_type=event.source_type,
        authored_at=event.occurred_at,
        driver=driver,
    )


async def _write_concepts(
    event: UnifiedEvent,
    root: str,
    weight: float,
    now: datetime,
    driver: AsyncDriver | None,
) -> list[str]:
    """Every Concept this event mentions, with expertise and its embedding."""

    linked: list[str] = []
    for concept in extract_concepts(event):
        resolved = await write_repository.resolve_concept_name(concept, driver=driver)
        name = resolved or concept
        await write_repository.upsert_concept(
            name=name, now=now, alias=concept if resolved else None, driver=driver
        )
        created = await write_repository.link_mentioned_in(
            concept_name=name,
            external_id=event.external_id,
            relevance_score=weight,
            now=now,
            driver=driver,
        )
        if created:
            await write_repository.increment_concept_source_count(name, driver=driver)
            # One contribution per event: a retry must not earn expertise
            # twice for the same source, so only a new MENTIONED_IN counts.
            await write_repository.increment_expertise(
                entity=root, concept_name=name, delta=weight, now=now, driver=driver
            )
        await store_embedding(
            raw_event_id=event.external_id,
            node_id=f"concept:{name}",
            node_type="Concept",
            text=name,
        )
        linked.append(name)
    return linked


async def _write_question(
    event: UnifiedEvent, root: str, driver: AsyncDriver | None
) -> str:
    """Question node for an unanswered QUESTION, aggregated by text."""

    return await write_repository.create_question(
        text=event.content[:DECISION_STATEMENT_MAX_CHARS],
        asked_by=root,
        asked_at=event.occurred_at,
        source_external_id=event.external_id,
        driver=driver,
    )


async def write_event(
    event: UnifiedEvent,
    *,
    classification: Classification,
    privacy_level: str,
    canonical_entity: str | None = None,
    driver: AsyncDriver | None = None,
) -> GraphWriteResult:
    """Write one event into the graph. Safe to call twice for one event.

    `canonical_entity` is the resolver's answer (Phase 6a). When it is None
    the author string is used as-is, which is the no-match case; either way
    ALIAS_OF is followed first so a merged identity never gets new
    relationships on the stale node.
    """

    author = canonical_entity or event.author or "unknown"
    root = await merge_repository.find_alias_root(author, driver=driver)
    replayed = (
        await repository.get_source_by_external_id(event.external_id, driver=driver)
    ) is not None
    if replayed:
        # A retry after a partial write used to return here, so the concepts,
        # decision or question the first attempt never wrote were lost and
        # /ingest/status reported zero nodes. Every write below is idempotent
        # for one event (MERGE on natural keys, a Decision uid derived from
        # external_id, expertise credited only for a new mention), so a retry
        # completes the write instead of dropping it.
        logger.info("graph.write_replayed", external_id=event.external_id)

    now = datetime.now(UTC)
    weight = _EXPERTISE_WEIGHTS[classification.message_type]
    claims = extract_claims(event.content)

    await _write_entity_and_source(event, root, privacy_level, claims, now, driver)
    concept_names = await _write_concepts(event, root, weight, now, driver)
    await store_embedding(
        raw_event_id=event.external_id,
        node_id=f"source:{event.external_id}",
        node_type="Source",
        text=event.content,
    )

    decision_id: str | None = None
    question_id: str | None = None
    reversed_ids: list[str] = []
    if classification.message_type is MessageType.DECISION:
        decision_id, reversed_ids = await write_decision(
            event, root, concept_names, classification, now, driver
        )
        await store_embedding(
            raw_event_id=event.external_id,
            node_id=f"decision:{decision_id}",
            node_type="Decision",
            text=decision_statement(event),
        )
    elif classification.message_type is MessageType.QUESTION:
        question_id = await _write_question(event, root, driver)

    contradictions = await detect_contradictions(
        event=event, concept_names=concept_names, claims=claims, driver=driver
    )

    logger.info(
        "graph.write_completed",
        external_id=event.external_id,
        message_type=classification.message_type,
        method=classification.method,
        concepts=len(concept_names),
        decision=decision_id is not None,
        reversed=len(reversed_ids),
        contradictions=len(contradictions),
    )
    return GraphWriteResult(
        external_id=event.external_id,
        source_created=not replayed,
        entity_canonical_name=root,
        concept_names=concept_names,
        decision_id=decision_id,
        reversed_decision_ids=reversed_ids,
        question_id=question_id,
        classification=classification,
        contradictions=contradictions,
    )
