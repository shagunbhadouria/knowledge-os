"""Typed contradiction detection: direct_factual, temporal, cross_source.

Claims and their regexes live in claims.py; the conflict-recording helpers
live in contradiction_checks.py. This module only orchestrates the checks.
"""

from __future__ import annotations

from datetime import datetime

from neo4j import AsyncDriver

from app.graph import contradiction_repository
from app.graph.claims import Claims as Claims
from app.graph.claims import ContradictionFinding as ContradictionFinding
from app.graph.claims import extract_claims as extract_claims
from app.graph.contradiction_checks import (
    _direct_factual_finding as _direct_factual_finding,
)
from app.graph.contradiction_checks import (
    _record_conflict as _record_conflict,
)
from app.graph.contradiction_checks import (
    _temporal_finding as _temporal_finding,
)
from app.shared.event_schema import UnifiedEvent
from app.shared.logger import get_logger

logger = get_logger(__name__)


async def detect_contradictions(
    *,
    event: UnifiedEvent,
    concept_names: list[str],
    claims: Claims,
    driver: AsyncDriver | None = None,
) -> list[ContradictionFinding]:
    """Check this event's claims against the graph and record conflicts."""

    findings: list[ContradictionFinding] = []
    at = event.occurred_at
    for concept in concept_names:
        if claims.choice or claims.negated_choice:
            findings.extend(
                await _check_choice(
                    event=event,
                    concept=concept,
                    claims=claims,
                    at=at,
                    driver=driver,
                )
            )
        if claims.owner:
            findings.extend(
                await _check_ownership(
                    event=event, concept=concept, owner=claims.owner, driver=driver
                )
            )
    return findings


async def _check_choice(
    *,
    event: UnifiedEvent,
    concept: str,
    claims: Claims,
    at: datetime,
    driver: AsyncDriver | None,
) -> list[ContradictionFinding]:
    asserted = claims.choice or claims.negated_choice or ""
    direct = await _direct_factual_finding(event, concept, asserted, at, driver)
    if direct is not None:
        return [direct]
    temporal = await _temporal_finding(event, concept, asserted, at, driver)
    return [temporal] if temporal is not None else []


async def _check_ownership(
    *,
    event: UnifiedEvent,
    concept: str,
    owner: str,
    driver: AsyncDriver | None,
) -> list[ContradictionFinding]:
    others = await contradiction_repository.conflicting_owner_sources(
        concept_name=concept,
        owner=owner,
        exclude_external_id=event.external_id,
        source_type=str(event.source_type),
        driver=driver,
    )
    if not others:
        return []
    source_ids = [event.external_id, others[0].external_id]
    key = contradiction_repository.contradiction_key(
        "cross_source_ownership", [concept], source_ids
    )
    description = (
        f"{event.external_id} ({event.source_type}) says {concept!r} is owned "
        f"by {owner!r}, while {others[0].external_id} "
        f"({others[0].source_type}) says it is owned by {others[0].value!r}."
    )
    created = await _record_conflict(
        contradiction_type="cross_source_ownership",
        description=description,
        concept=concept,
        detected_at=event.occurred_at,
        key=key,
        driver=driver,
    )
    logger.info(
        "graph.contradiction_detected",
        contradiction_type="cross_source_ownership",
        concept=concept,
        created=created,
    )
    return [
        ContradictionFinding(
            contradiction_type="cross_source_ownership",
            description=description,
            concept_names=[concept],
            source_ids=source_ids,
            created=created,
            key=key,
        )
    ]
