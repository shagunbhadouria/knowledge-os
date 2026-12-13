"""Resolved-event writer: one normalised event -> temporal graph updates.

Blueprint Phase 6 deliverables covered here:
- Graph writer creating/updating Concept, Entity, Decision, Source, Question
  with temporal validity windows.
- Decision provenance: decided_at, decided_by, source_url, status on every
  Decision, plus which method classified it.
- EXPERTISE_IN updated on every Entity contribution to a Concept, weighted
  by message type (DECISION highest).
- valid_until set on the superseded Decision when a Decision is reversed.

**Where concepts come from** (Blueprint silent — logged decision). There is
no NER/extraction component in Phase 6, so the writer takes concepts from
`event.metadata["concepts"]` when the normaliser supplies them, and
otherwise falls back to the one structured topical field each source
actually has: GitHub `repo`, Slack `channel`, file `file_name`. That is a
coarse, deterministic, inspectable extraction — never an invented keyword
guess — and it is labelled as such in the CHANGELOG so Phase 7 can improve
it without archaeology.

**Reversal detection** (Blueprint silent on the mechanism). A new DECISION
only supersedes an existing active Decision when it *says* it reverses
something (REVERSAL_PHRASES) AND an active Decision exists on the same
concept. Silence is not a reversal: two decisions about the same concept
are a contradiction, which is Phase 6c's job, and conflating the two would
retire decisions nobody retired.

**Multi-worker safety** (the "one graph-writing consumer" question). Every
write below is idempotent or atomic (see app/graph/write_repository.py), and
the writer holds no in-process state, so any number of consumer workers can
run. No leader election is used because none is needed: the risk was
duplicate nodes and lost increments, and MERGE on natural keys plus atomic
`+=` removes both.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from neo4j import AsyncDriver

from app.database.mongo_repository import insert_embedding
from app.entity_resolution import merge_repository
from app.graph import repository, write_repository
from app.graph.classifier import Classification, MessageType
from app.graph.contradiction_detector import (
    ContradictionFinding,
    detect_contradictions,
    extract_claims,
)
from app.shared.constants import (
    CONTENT_PREVIEW_CHARS,
    DECISION_STATEMENT_MAX_CHARS,
    EXPERTISE_WEIGHT_CONTEXT,
    EXPERTISE_WEIGHT_DECISION,
    EXPERTISE_WEIGHT_NOISE,
    EXPERTISE_WEIGHT_QUESTION,
    EXPERTISE_WEIGHT_SOLUTION,
    REVERSAL_PHRASES,
)
from app.shared.event_schema import UnifiedEvent
from app.shared.logger import get_logger

logger = get_logger(__name__)

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def _decision_uid(external_id: str) -> str:
    """Stable Decision uid for the source event that decided it.

    A Decision has no natural key, and retries must not create a second
    copy of the same decision. Deriving the uid from external_id gives the
    graph writer a natural key without changing the schema.
    """

    return uuid5(NAMESPACE_URL, f"omnirag:decision:{external_id}").hex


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
    reported neo4j_nodes_created 0.

    The prefix matches the one already used for the embeddings
    collection (`concept:{name}`), so a stored id can be traced back to
    the embedding document as well as to the node.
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


def is_reversal(text: str) -> str | None:
    """The reversal phrase found, or None (logged by the caller)."""

    lowered = text.lower()
    for phrase in REVERSAL_PHRASES:
        if phrase in lowered:
            return phrase
    return None


def decision_statement(event: UnifiedEvent) -> str:
    """First sentence of the content, trimmed to the stored maximum.

    A Slack message can be 3000 characters of reasoning around one choice;
    the Decision node stores the claim, and the Source keeps the full text.
    """

    content = event.content.strip()
    first = _SENTENCE_END.split(content, maxsplit=1)[0].strip()
    return (first or content)[:DECISION_STATEMENT_MAX_CHARS]


async def _insert_concept_embeddings(
    external_id: str, concept_names: list[str]
) -> None:
    """Insert embeddings for concepts that do not already have one."""
    from app.entity_resolution.stage2_semantic import get_embedding_model

    for concept_name in concept_names:
        from app.database.mongo_repository import find_embedding_by_neo4j_node_id

        existing_emb = await find_embedding_by_neo4j_node_id(f"concept:{concept_name}")
        if not existing_emb:
            model = get_embedding_model()
            import asyncio
            from typing import Any as _Any

            def _encode(m: _Any, c: str) -> list[float]:
                result = m.encode(c, normalize_embeddings=True).tolist()
                return list(result)

            vector = await asyncio.to_thread(_encode, model, concept_name)
            await insert_embedding(
                raw_event_id=external_id,
                neo4j_node_id=f"concept:{concept_name}",
                node_type="Concept",
                content_text=concept_name,
                embedding=vector,
            )


async def _link_concepts(
    concept_names: list[str],
    external_id: str,
    entity: str,
    weight: float,
    now: datetime,
    driver: AsyncDriver | None,
) -> list[str]:
    """Resolve, upsert and link each concept to the event source."""
    linked: list[str] = []
    for concept in concept_names:
        resolved = await write_repository.resolve_concept_name(concept, driver=driver)
        name = resolved or concept
        await write_repository.upsert_concept(
            name=name, now=now, alias=concept if resolved else None, driver=driver
        )
        created = await write_repository.link_mentioned_in(
            concept_name=name,
            external_id=external_id,
            relevance_score=weight,
            now=now,
            driver=driver,
        )
        if created:
            await write_repository.increment_concept_source_count(name, driver=driver)
            await write_repository.increment_expertise(
                entity=entity, concept_name=name, delta=weight, now=now, driver=driver
            )
        linked.append(name)
    return linked


async def _upsert_source_and_entity(
    event: UnifiedEvent,
    root: str,
    claims: Any,
    now: datetime,
    driver: AsyncDriver | None,
) -> None:
    """Upsert the entity, source and authored link for one event."""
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
        privacy_level="internal_knowledge",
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


async def _handle_message_type(
    event: UnifiedEvent,
    root: str,
    linked_concepts: list[str],
    classification: Classification,
    now: datetime,
    driver: AsyncDriver | None,
) -> tuple[str | None, str | None, list[str]]:
    """Handle decision/question message types and return ids."""
    decision_id: str | None = None
    question_id: str | None = None
    reversed_ids: list[str] = []
    if classification.message_type is MessageType.DECISION:
        decision_id, reversed_ids = await _write_decision(
            event, root, linked_concepts, classification, now, driver
        )
    elif classification.message_type is MessageType.QUESTION:
        question_id = await write_repository.create_question(
            text=event.content[:DECISION_STATEMENT_MAX_CHARS],
            asked_by=root,
            asked_at=event.occurred_at,
            source_external_id=event.external_id,
            driver=driver,
        )
    return decision_id, question_id, reversed_ids


def _build_write_result(
    event: UnifiedEvent,
    replayed: bool,
    root: str,
    linked_concepts: list[str],
    decision_id: str | None,
    reversed_ids: list[str],
    question_id: str | None,
    classification: Classification,
    contradictions: list[Any],
) -> GraphWriteResult:
    """Build the GraphWriteResult and log completion."""
    logger.info(
        "graph.write_completed",
        external_id=event.external_id,
        message_type=classification.message_type,
        method=classification.method,
        concepts=len(linked_concepts),
        decision=decision_id is not None,
        reversed=len(reversed_ids),
        contradictions=len(contradictions),
    )
    return GraphWriteResult(
        external_id=event.external_id,
        source_created=not replayed,
        entity_canonical_name=root,
        concept_names=linked_concepts,
        decision_id=decision_id,
        reversed_decision_ids=reversed_ids,
        question_id=question_id,
        classification=classification,
        contradictions=contradictions,
    )


async def write_event(
    event: UnifiedEvent,
    *,
    classification: Classification,
    canonical_entity: str | None = None,
    driver: AsyncDriver | None = None,
) -> GraphWriteResult:
    """Write one event into the graph. Safe to call twice for one event."""

    author = canonical_entity or event.author or "unknown"
    root = await merge_repository.find_alias_root(author, driver=driver)

    existing = await repository.get_source_by_external_id(
        event.external_id, driver=driver
    )
    replayed = existing is not None
    if replayed:
        logger.info("graph.write_replayed", external_id=event.external_id)

    now = datetime.now(UTC)
    concept_names = extract_concepts(event)
    weight = _EXPERTISE_WEIGHTS[classification.message_type]
    claims = extract_claims(event.content)

    await _upsert_source_and_entity(event, root, claims, now, driver)

    linked_concepts = await _link_concepts(
        concept_names, event.external_id, root, weight, now, driver
    )

    # --- DEBT-008: Insert embedding for the concept (idempotent) ---
    await _insert_concept_embeddings(event.external_id, linked_concepts)

    decision_id, question_id, reversed_ids = await _handle_message_type(
        event, root, linked_concepts, classification, now, driver
    )

    contradictions = await detect_contradictions(
        event=event, concept_names=linked_concepts, claims=claims, driver=driver
    )

    return _build_write_result(
        event,
        replayed,
        root,
        linked_concepts,
        decision_id,
        reversed_ids,
        question_id,
        classification,
        contradictions,
    )


async def _supersede_older_decision(
    concept_names: list[str],
    decision_id: str,
    event: UnifiedEvent,
    driver: AsyncDriver | None,
) -> list[str]:
    """Supersede the newest active decision if this reverses it."""
    active = await write_repository.active_decisions_for_concepts(
        concept_names, driver=driver
    )
    active = [d for d in active if d.decision_id != decision_id]
    reversed_ids: list[str] = []
    if active:
        target = active[0]
        if target.decision_id != decision_id:
            superseded = await write_repository.supersede_decision(
                decision_id=target.decision_id,
                new_decision_id=decision_id,
                reversed_at=event.occurred_at,
                reason="reversal",
                driver=driver,
            )
            if superseded:
                reversed_ids.append(target.decision_id)
                logger.info(
                    "graph.decision_reversed",
                    old_decision=target.decision_id,
                    new_decision=decision_id,
                    phrase=is_reversal(event.content),
                )
    return reversed_ids


async def _write_decision(
    event: UnifiedEvent,
    author: str,
    concept_names: list[str],
    classification: Classification,
    now: datetime,
    driver: AsyncDriver | None,
) -> tuple[str, list[str]]:
    """Create the Decision, then supersede an older one if this reverses it."""

    statement = decision_statement(event)
    decision_uid = _decision_uid(event.external_id)
    decision_existed = await write_repository.decision_exists(
        decision_uid, driver=driver
    )
    decision_id = await write_repository.create_decision(
        statement=statement,
        decided_by=author,
        source_url=event.url,
        decided_at=event.occurred_at,
        uid=decision_uid,
        driver=driver,
    )
    await write_repository.link_decided(
        entity=author,
        decision_id=decision_id,
        decided_at=event.occurred_at,
        confidence=classification.confidence,
        driver=driver,
    )
    await write_repository.link_decision_caused_concepts(
        decision_id=decision_id,
        concept_names=concept_names,
        established_at=event.occurred_at,
        causal_evidence=(
            f"{classification.method} classification of source {event.external_id}"
        ),
        confidence=classification.confidence,
        driver=driver,
    )

    reversal = is_reversal(event.content)
    if decision_existed or reversal is None or not concept_names:
        return decision_id, []

    reversed_ids = await _supersede_older_decision(
        concept_names, decision_id, event, driver
    )
    return decision_id, reversed_ids
