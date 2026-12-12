"""Decision node writes: provenance, reversal detection, supersession.

Split out of app/graph/writer.py so both files stay under the 300-line limit
(plan rule 6) while `write_event` is split. `write_event` calls
`write_decision` only for DECISION messages.

Reversal rule (Blueprint silent on the mechanism): a new DECISION supersedes
an existing active Decision only when it says it reverses something
(REVERSAL_PHRASES) AND an active Decision exists on the same concept.
Silence is not a reversal: two decisions about one concept are a
contradiction, which is Phase 6c's job.
"""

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


def decision_uid(external_id: str) -> str:
    """Stable Decision uid for the source event that decided it.

    A Decision has no natural key, and retries must not create a second copy.
    Deriving the uid from external_id gives the writer a natural key without
    changing the schema.
    """

    return uuid5(NAMESPACE_URL, f"omnirag:decision:{external_id}").hex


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
    the Decision stores the claim, and the Source keeps the full text.
    """

    content = event.content.strip()
    first = _SENTENCE_END.split(content, maxsplit=1)[0].strip()
    return (first or content)[:DECISION_STATEMENT_MAX_CHARS]


async def write_decision(
    event: UnifiedEvent,
    author: str,
    concept_names: list[str],
    classification: Classification,
    now: datetime,
    driver: AsyncDriver | None,
) -> tuple[str, list[str]]:
    """Create the Decision, then supersede an older one if this reverses it.

    Order matters: the new Decision must exist before SUPERSEDES can point at
    it, and `superseded_by` stores the new Decision's uid.
    """

    statement = decision_statement(event)
    uid = decision_uid(event.external_id)
    # The uid is stable per event, so an existing node means this step ran
    # before. Reversal detection must not run twice: on a retry the original
    # target is already superseded, and picking the newest active decision
    # again could retire an unrelated one.
    existed = await write_repository.decision_exists(uid, driver=driver)
    decision_id = await write_repository.create_decision(
        statement=statement,
        decided_by=author,
        source_url=event.url,
        decided_at=event.occurred_at,
        uid=uid,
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
    if existed or reversal is None or not concept_names:
        return decision_id, []

    active = await write_repository.active_decisions_for_concepts(
        concept_names, driver=driver
    )
    # The new decision was already created above and linked to these concepts,
    # so it shows up in the active list and cannot supersede itself.
    active = [d for d in active if d.decision_id != decision_id]
    if not active:
        return decision_id, []
    # Only the newest active decision is superseded: a reversal phrase in one
    # message is not evidence that every active decision was retired.
    target = active[0]
    superseded = await write_repository.supersede_decision(
        decision_id=target.decision_id,
        new_decision_id=decision_id,
        reversed_at=event.occurred_at,
        reason="reversal",
        driver=driver,
    )
    if not superseded:
        return decision_id, []
    logger.info(
        "graph.decision_reversed",
        old_decision=target.decision_id,
        new_decision=decision_id,
        phrase=reversal,
    )
    return decision_id, [target.decision_id]
