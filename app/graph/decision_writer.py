"""Decision node creation and reversal detection for one event."""

from __future__ import annotations

import re
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from neo4j import AsyncDriver

from app.graph import write_repository
from app.graph.classifier import Classification
from app.shared.constants import DECISION_STATEMENT_MAX_CHARS, REVERSAL_PHRASES
from app.shared.event_schema import UnifiedEvent
from app.shared.logger import get_logger

logger = get_logger(__name__)

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def _decision_uid(external_id: str) -> str:
    """Stable Decision uid for the source event that decided it."""

    return uuid5(NAMESPACE_URL, f"omnirag:decision:{external_id}").hex


def is_reversal(text: str) -> str | None:
    """The reversal phrase found, or None (logged by the caller)."""

    lowered = text.lower()
    for phrase in REVERSAL_PHRASES:
        if phrase in lowered:
            return phrase
    return None


def decision_statement(event: UnifiedEvent) -> str:
    """First sentence of the content, trimmed to the stored maximum."""

    content = event.content.strip()
    first = _SENTENCE_END.split(content, maxsplit=1)[0].strip()
    return (first or content)[:DECISION_STATEMENT_MAX_CHARS]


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
    if not active:
        return []
    target = active[0]
    superseded = await write_repository.supersede_decision(
        decision_id=target.decision_id,
        new_decision_id=decision_id,
        reversed_at=event.occurred_at,
        reason="reversal",
        driver=driver,
    )
    if not superseded:
        return []
    logger.info(
        "graph.decision_reversed",
        old_decision=target.decision_id,
        new_decision=decision_id,
        phrase=is_reversal(event.content),
    )
    return [target.decision_id]


async def _write_decision(
    event: UnifiedEvent,
    author: str,
    concept_names: list[str],
    classification: Classification,
    now: datetime,
    driver: AsyncDriver | None,
    unvetted: bool = False,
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
        unvetted=unvetted,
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
