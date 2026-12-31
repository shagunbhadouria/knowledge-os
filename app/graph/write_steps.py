"""Reusable write steps for one event: concepts, source/entity, message type."""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.graph import write_repository
from app.graph.classifier import Classification, MessageType
from app.graph.decision_writer import _write_decision
from app.shared.constants import CONTENT_PREVIEW_CHARS, DECISION_STATEMENT_MAX_CHARS
from app.shared.event_schema import UnifiedEvent


async def _link_concepts(
    concept_names: list[str],
    external_id: str,
    entity: str,
    weight: float,
    now: Any,
    driver: AsyncDriver | None,
    unvetted: bool = False,
) -> list[str]:
    """Resolve, upsert and link each concept to the event source."""

    linked: list[str] = []
    for concept in concept_names:
        resolved = await write_repository.resolve_concept_name(concept, driver=driver)
        name = resolved or concept
        await write_repository.upsert_concept(
            name=name,
            now=now,
            alias=concept if resolved else None,
            unvetted=unvetted,
            driver=driver,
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
    now: Any,
    driver: AsyncDriver | None,
    privacy_level: str = "internal_knowledge",
    unvetted: bool = False,
) -> None:
    """Upsert the entity, source and authored link for one event."""

    await write_repository.upsert_entity(
        canonical_name=root,
        primary_source=str(event.source_type),
        now=now,
        alias=event.author if event.author and event.author != root else None,
        unvetted=unvetted,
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
        unvetted=unvetted,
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
    now: Any,
    driver: AsyncDriver | None,
    unvetted: bool = False,
) -> tuple[str | None, str | None, list[str]]:
    """Handle decision/question message types and return ids."""

    decision_id: str | None = None
    question_id: str | None = None
    reversed_ids: list[str] = []
    if classification.message_type is MessageType.DECISION:
        decision_id, reversed_ids = await _write_decision(
            event, root, linked_concepts, classification, now, driver, unvetted=unvetted
        )
    elif classification.message_type is MessageType.QUESTION:
        question_id = await write_repository.create_question(
            text=event.content[:DECISION_STATEMENT_MAX_CHARS],
            asked_by=root,
            asked_at=event.occurred_at,
            source_external_id=event.external_id,
            unvetted=unvetted,
            driver=driver,
        )
    return decision_id, question_id, reversed_ids
