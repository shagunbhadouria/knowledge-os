"""Typed contradiction detection: direct_factual, temporal, cross_source_ownership.

Blueprint Phase 6 delivers the three types and a Contradiction node "created
when contradiction detection finds conflicting claims". It does not say how
a claim is represented or how a conflict is classified. This module is that
decision, logged in the CHANGELOG:

- **Claims are extracted deterministically** from the text with a small,
  fixed set of English patterns (choice, negation, ownership). No LLM is
  used: a contradiction node is evidence a human may act on, and a
  hallucinated conflict would be worse than a missed one. Every pattern is
  listed in one place and tested.
- **direct_factual** — two Sources mention the same Concept and assert
  *different current values* for it ("we use MongoDB" vs "we use
  PostgreSQL"), with neither superseded.
- **temporal** — a Source asserts a value as current *after* the graph
  recorded that value's Decision was retired. The conflict is explained by
  time, not by a factual dispute, which is exactly why it is a separate
  type: the answer is "that changed in March", not "two sources disagree".
- **cross_source_ownership** — two Sources of *different* source types claim
  different owners for the same Concept. Same-source disagreement is a
  discussion; cross-source disagreement is the failure mode the type names.

Deduplication: every finding has a deterministic key, and the Contradiction
node is MERGE'd on it, so replaying an event cannot create a second copy of
the same conflict.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from neo4j import AsyncDriver

from app.graph import contradiction_repository
from app.shared.event_schema import UnifiedEvent
from app.shared.logger import get_logger

logger = get_logger(__name__)

# "we use X", "we moved to X", "we're on X", "we run X". The object stops at
# whitespace/punctuation so "we use MongoDB 7.x" yields "MongoDB".
# "we're" is matched as part of the subject (we(?:'re)?) rather than as a
# verb prefix: in "We're using Kafka" there is no space between "we" and
# "'re", so a verb-first pattern silently missed the most common phrasing.
_SUBJECT = r"(?:we(?:['\u2019]re)?|the team)"
# "decided to" is an optional prefix: production events say "We decided to
# use X" / "We decided to move to X", and the decision marker lives in the
# same message. The negation side matches "no longer" in the same way.
_DECIDED = r"(?:decided to\s+)?"
_CHOICE = re.compile(
    rf"\b{_SUBJECT}\s+{_DECIDED}(?:now\s+)?(?:use|uses|using|moved to|"
    r"moving to|switched to|adopted|standardised on|standardized on|"
    r"run|runs)\s+([A-Za-z0-9][\w.+-]*)",
    re.IGNORECASE,
)
_NEGATED_CHOICE = re.compile(
    rf"\b{_SUBJECT}\s+{_DECIDED}(?:no longer use|no longer using|stopped "
    r"using|moved away from|moving away from)\s+([A-Za-z0-9][\w.+-]*)",
    re.IGNORECASE,
)
_OWNS = re.compile(
    r"\b([A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*)?)\s+(?:owns|maintains)\s+"
    r"([A-Za-z0-9][\w.#-]*)",
)
_OWNED_BY = re.compile(
    r"\b([A-Za-z0-9][\w.#-]*)\s+is\s+(?:owned|maintained)\s+by\s+"
    r"([A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*)?)"
)


@dataclass(frozen=True)
class Claims:
    """What one message asserts, as structured values (never free text)."""

    choice: str | None = None
    negated_choice: str | None = None
    owner: str | None = None


@dataclass(frozen=True)
class ContradictionFinding:
    contradiction_type: str
    description: str
    concept_names: list[str]
    source_ids: list[str]
    created: bool = False
    key: str = ""
    extra: dict[str, str] = field(default_factory=dict)


def extract_claims(text: str) -> Claims:
    """First choice/negation/ownership assertion in the text.

    First-only is deliberate: one message asserting three unrelated
    technology choices would otherwise create three claims on one Source,
    and the Source's claim fields are singular by design. Multi-claim
    extraction needs a claims collection, which is a Phase 7+ schema change.
    """

    negated = _NEGATED_CHOICE.search(text)
    choice = _CHOICE.search(text)
    owns = _OWNS.search(text)
    owned_by = _OWNED_BY.search(text)

    return Claims(
        choice=choice.group(1) if choice else None,
        negated_choice=negated.group(1) if negated else None,
        owner=(owns.group(1) if owns else (owned_by.group(2) if owned_by else None)),
    )


async def detect_contradictions(
    *,
    event: UnifiedEvent,
    concept_names: list[str],
    claims: Claims,
    driver: AsyncDriver | None = None,
) -> list[ContradictionFinding]:
    """Check this event's claims against the graph and record conflicts.

    Called after the Source and its MENTIONED_IN edges exist, so the queries
    below see the event itself and explicitly exclude it.
    """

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
    findings: list[ContradictionFinding] = []
    asserted = claims.choice or claims.negated_choice or ""

    # A negation ("we no longer use X") contradicts a positive claim for the
    # same X, so both sides are compared on the object they name.
    others = await contradiction_repository.conflicting_choice_sources(
        concept_name=concept,
        choice=asserted,
        exclude_external_id=event.external_id,
        driver=driver,
    )
    if others:
        source_ids = [event.external_id, others[0].external_id]
        key = contradiction_repository.contradiction_key(
            "direct_factual", [concept], source_ids
        )
        description = (
            f"{event.external_id} asserts {concept!r} is {asserted!r}, "
            f"conflicting with {others[0].external_id} "
            f"asserting {others[0].value!r}."
        )
        record = await contradiction_repository.record_contradiction(
            contradiction_type="direct_factual",
            description=description,
            concept_names=[concept],
            detected_at=at,
            key=key,
            driver=driver,
        )
        if record.created:
            await contradiction_repository.increment_concept_contradiction_count(
                [concept], driver=driver
            )
        findings.append(
            ContradictionFinding(
                contradiction_type="direct_factual",
                description=description,
                concept_names=[concept],
                source_ids=source_ids,
                created=record.created,
                key=key,
            )
        )
        return findings

    # No live disagreement: check whether the claim was already retired.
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
        record = await contradiction_repository.record_contradiction(
            contradiction_type="temporal",
            description=description,
            concept_names=[concept],
            detected_at=at,
            key=key,
            driver=driver,
        )
        if record.created:
            await contradiction_repository.increment_concept_contradiction_count(
                [concept], driver=driver
            )
        findings.append(
            ContradictionFinding(
                contradiction_type="temporal",
                description=description,
                concept_names=[concept],
                source_ids=source_ids,
                created=record.created,
                key=key,
            )
        )
        break

    return findings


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
    record = await contradiction_repository.record_contradiction(
        contradiction_type="cross_source_ownership",
        description=description,
        concept_names=[concept],
        detected_at=event.occurred_at,
        key=key,
        driver=driver,
    )
    if record.created:
        await contradiction_repository.increment_concept_contradiction_count(
            [concept], driver=driver
        )
    logger.info(
        "graph.contradiction_detected",
        contradiction_type="cross_source_ownership",
        concept=concept,
        created=record.created,
    )
    return [
        ContradictionFinding(
            contradiction_type="cross_source_ownership",
            description=description,
            concept_names=[concept],
            source_ids=source_ids,
            created=record.created,
            key=key,
        )
    ]
