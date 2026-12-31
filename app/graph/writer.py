"""Resolved-event writer: one normalised event -> temporal graph updates.

Creates Concept, Entity, Decision, Source and Question nodes with temporal
validity windows, updates EXPERTISE_IN, and detects contradictions. Concept
extraction lives in concepts.py; decision/reversal logic in decision_writer.py;
shared write steps in write_steps.py.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from neo4j import AsyncDriver

from app.database.mongo_repository import insert_embedding
from app.entity_resolution import merge_repository
from app.graph import repository
from app.graph.classifier import Classification, MessageType
from app.graph.concepts import extract_concepts as extract_concepts
from app.graph.contradiction_detector import (
    Claims,
    detect_contradictions,
    extract_claims,
)
from app.graph.decision_writer import (
    _decision_uid as _decision_uid,
)
from app.graph.decision_writer import (
    _supersede_older_decision as _supersede_older_decision,
)
from app.graph.decision_writer import (
    _write_decision as _write_decision,
)
from app.graph.decision_writer import (
    decision_statement as decision_statement,
)
from app.graph.decision_writer import (
    is_reversal as is_reversal,
)
from app.graph.results import GraphWriteResult as GraphWriteResult
from app.graph.results import neo4j_node_ids as neo4j_node_ids
from app.graph.write_steps import (
    _handle_message_type as _handle_message_type,
)
from app.graph.write_steps import (
    _link_concepts as _link_concepts,
)
from app.graph.write_steps import (
    _upsert_source_and_entity as _upsert_source_and_entity,
)
from app.shared.constants import (
    EXPERTISE_WEIGHT_CONTEXT,
    EXPERTISE_WEIGHT_DECISION,
    EXPERTISE_WEIGHT_NOISE,
    EXPERTISE_WEIGHT_QUESTION,
    EXPERTISE_WEIGHT_SOLUTION,
)
from app.shared.event_schema import PrivacyLevel, UnifiedEvent
from app.shared.logger import get_logger

logger = get_logger(__name__)

_EXPERTISE_WEIGHTS: dict[MessageType, float] = {
    MessageType.DECISION: EXPERTISE_WEIGHT_DECISION,
    MessageType.SOLUTION: EXPERTISE_WEIGHT_SOLUTION,
    MessageType.CONTEXT: EXPERTISE_WEIGHT_CONTEXT,
    MessageType.QUESTION: EXPERTISE_WEIGHT_QUESTION,
    MessageType.NOISE: EXPERTISE_WEIGHT_NOISE,
}


async def _insert_concept_embeddings(
    external_id: str, concept_names: list[str], *, unvetted: bool = False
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
                unvetted=unvetted,
            )


async def _insert_source_embedding(
    external_id: str, content: str, *, unvetted: bool = False
) -> None:
    """Insert an embedding for the Source content (idempotent)."""
    from app.database.mongo_repository import find_embedding_by_neo4j_node_id
    from app.entity_resolution.stage2_semantic import get_embedding_model

    existing = await find_embedding_by_neo4j_node_id(f"source:{external_id}")
    if existing:
        return
    model = get_embedding_model()
    import asyncio

    def _encode(m: Any, c: str) -> list[float]:
        result = m.encode(c, normalize_embeddings=True).tolist()
        return list(result)

    vector = await asyncio.to_thread(_encode, model, content)
    await insert_embedding(
        raw_event_id=external_id,
        neo4j_node_id=f"source:{external_id}",
        node_type="Source",
        content_text=content,
        embedding=vector,
        unvetted=unvetted,
    )


async def _insert_decision_embedding(
    decision_id: str, statement: str, *, unvetted: bool = False
) -> None:
    """Insert an embedding for a Decision statement (idempotent)."""
    from app.database.mongo_repository import find_embedding_by_neo4j_node_id
    from app.entity_resolution.stage2_semantic import get_embedding_model

    node_id = f"decision:{decision_id}"
    existing = await find_embedding_by_neo4j_node_id(node_id)
    if existing:
        return
    model = get_embedding_model()
    import asyncio

    def _encode(m: Any, c: str) -> list[float]:
        result = m.encode(c, normalize_embeddings=True).tolist()
        return list(result)

    vector = await asyncio.to_thread(_encode, model, statement)
    await insert_embedding(
        raw_event_id=decision_id,
        neo4j_node_id=node_id,
        node_type="Decision",
        content_text=statement,
        embedding=vector,
        unvetted=unvetted,
    )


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


def _privacy_value(privacy_level: str | PrivacyLevel | None) -> str:
    if isinstance(privacy_level, PrivacyLevel):
        return privacy_level.value
    return privacy_level or "internal_knowledge"


async def _write_core(
    event: UnifiedEvent,
    root: str,
    classification: Classification,
    level: str,
    skip_llm: bool,
    now: datetime,
    driver: AsyncDriver | None,
    *,
    unvetted: bool = False,
) -> tuple[list[str], str | None, list[str], str | None, Claims]:
    """Write concepts, embeddings and the decision/question for one event."""

    concept_names = await extract_concepts(event, skip_llm=skip_llm)
    weight = _EXPERTISE_WEIGHTS[classification.message_type]
    claims = extract_claims(event.content)
    if claims.topic and all(
        claims.topic.lower() != name.lower() for name in concept_names
    ):
        concept_names.append(claims.topic)
    await _upsert_source_and_entity(
        event, root, claims, now, driver, privacy_level=level, unvetted=unvetted
    )
    linked = await _link_concepts(
        concept_names, event.external_id, root, weight, now, driver, unvetted=unvetted
    )
    await _insert_concept_embeddings(event.external_id, linked, unvetted=unvetted)
    await _insert_source_embedding(event.external_id, event.content, unvetted=unvetted)
    decision_id, question_id, reversed_ids = await _handle_message_type(
        event, root, linked, classification, now, driver, unvetted=unvetted
    )
    if decision_id:
        await _insert_decision_embedding(
            decision_id, decision_statement(event), unvetted=unvetted
        )
    return linked, decision_id, reversed_ids, question_id, claims


async def write_event(
    event: UnifiedEvent,
    *,
    classification: Classification,
    canonical_entity: str | None = None,
    driver: AsyncDriver | None = None,
    privacy_level: str | PrivacyLevel | None = None,
    skip_llm: bool = False,
    unvetted: bool = False,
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
        await _insert_source_embedding(
            event.external_id, event.content, unvetted=unvetted
        )
        return _build_write_result(
            event, True, root, [], None, [], None, classification, []
        )

    now = datetime.now(UTC)
    level = _privacy_value(privacy_level)
    linked, decision_id, reversed_ids, question_id, claims = await _write_core(
        event, root, classification, level, skip_llm, now, driver, unvetted=unvetted
    )
    contradictions = await detect_contradictions(
        event=event, concept_names=linked, claims=claims, driver=driver
    )
    return _build_write_result(
        event,
        replayed,
        root,
        linked,
        decision_id,
        reversed_ids,
        question_id,
        classification,
        contradictions,
    )
