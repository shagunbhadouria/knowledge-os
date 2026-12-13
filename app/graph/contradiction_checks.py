"""Conflict recording helpers for choice and ownership checks."""

from __future__ import annotations

from datetime import datetime

from neo4j import AsyncDriver

from app.graph import contradiction_repository
from app.graph.claims import ContradictionFinding
from app.shared.event_schema import UnifiedEvent


async def _record_conflict(
    *,
    contradiction_type: str,
    description: str,
    concept: str,
    detected_at: datetime,
    key: str,
    driver: AsyncDriver | None,
) -> bool:
    """MERGE the contradiction node and bump the concept count when new."""

    record = await contradiction_repository.record_contradiction(
        contradiction_type=contradiction_type,
        description=description,
        concept_names=[concept],
        detected_at=detected_at,
        key=key,
        driver=driver,
    )
    if record.created:
        await contradiction_repository.increment_concept_contradiction_count(
            [concept], driver=driver
        )
    return record.created


async def _direct_factual_finding(
    event: UnifiedEvent,
    concept: str,
    asserted: str,
    at: datetime,
    driver: AsyncDriver | None,
) -> ContradictionFinding | None:
    others = await contradiction_repository.conflicting_choice_sources(
        concept_name=concept,
        choice=asserted,
        exclude_external_id=event.external_id,
        driver=driver,
    )
    if not others:
        return None
    source_ids = [event.external_id, others[0].external_id]
    key = contradiction_repository.contradiction_key(
        "direct_factual", [concept], source_ids
    )
    description = (
        f"{event.external_id} asserts {concept!r} is {asserted!r}, "
        f"conflicting with {others[0].external_id} "
        f"asserting {others[0].value!r}."
    )
    created = await _record_conflict(
        contradiction_type="direct_factual",
        description=description,
        concept=concept,
        detected_at=at,
        key=key,
        driver=driver,
    )
    return ContradictionFinding(
        contradiction_type="direct_factual",
        description=description,
        concept_names=[concept],
        source_ids=source_ids,
        created=created,
        key=key,
    )


async def _temporal_finding(
    event: UnifiedEvent,
    concept: str,
    asserted: str,
    at: datetime,
    driver: AsyncDriver | None,
) -> ContradictionFinding | None:
    retired = await contradiction_repository.retired_decisions_for_concept(
        concept_name=concept, at=at, driver=driver
    )
    for decision in retired:
        if asserted.lower() not in decision.statement.lower():
            continue
        source_ids = [event.external_id]
        key = contradiction_repository.contradiction_key(
            "temporal", [concept], [*source_ids, decision.decision_id]
        )
        description = (
            f"{event.external_id} asserts {concept!r} is {asserted!r} at "
            f"{at.isoformat()}, but that value was retired at "
            f"{decision.valid_until.isoformat()} (decision "
            f"{decision.decision_id})."
        )
        created = await _record_conflict(
            contradiction_type="temporal",
            description=description,
            concept=concept,
            detected_at=at,
            key=key,
            driver=driver,
        )
        return ContradictionFinding(
            contradiction_type="temporal",
            description=description,
            concept_names=[concept],
            source_ids=source_ids,
            created=created,
            key=key,
        )
    return None
