"""Per-event processing run by the stream consumer (Blueprint 2.7
steps 6-7, Phase 5 scope).

Phase 5 stops after privacy classification. Entity resolution and the
Neo4j write (steps 8-12) are Phase 6: they plug in here, between the
privacy gate and the final status update, as additional stages. Until
then a non-private event keeps processing_status "pending" - it has NOT
reached the graph, and reporting "processed" would be a lie. raw_events
are never deleted, so Phase 6 can replay every pending, non-private
event (Blueprint 2.3).

Idempotent by design (Phase 5 note): the consumer may deliver the same
message twice after a crash before XACK. Re-running this function on an
event produces the same result.
"""

from __future__ import annotations

from enum import StrEnum

from app.database.mongo_repository import (
    find_raw_event_by_id,
    update_raw_event_processing_status,
)
from app.ingestion.privacy_classifier import EXCLUDED_PRIVACY_LEVELS, classify_privacy
from app.shared.errors import NotFoundError
from app.shared.event_schema import ProcessingState
from app.shared.logger import get_logger

logger = get_logger(__name__)


_FINISHED_STATES = frozenset(
    {ProcessingState.PROCESSED, ProcessingState.EXCLUDED_PRIVATE}
)


class ProcessingOutcome(StrEnum):
    EXCLUDED_PRIVATE = "excluded_private"
    CLASSIFIED = "classified"
    ALREADY_DONE = "already_done"


async def process_raw_event(raw_event_id: str) -> ProcessingOutcome:
    """Classify one raw event's privacy and record the result.

    Raises NotFoundError if the raw_events document is missing (must
    not be silently swallowed, R-41) - the consumer retries, then
    dead-letters it.
    """

    doc = await find_raw_event_by_id(raw_event_id)
    if doc is None:
        raise NotFoundError(f"raw_events document {raw_event_id} not found.")

    status = doc.get("processing_status")
    if status in _FINISHED_STATES:
        return ProcessingOutcome.ALREADY_DONE

    external_id = str(doc["external_id"])
    level = await classify_privacy(str(doc["normalized_event"]["content"]))

    if level in EXCLUDED_PRIVACY_LEVELS:
        await update_raw_event_processing_status(
            external_id,
            status=ProcessingState.EXCLUDED_PRIVATE,
            privacy_level=level.value,
        )
        logger.info("ingest.excluded_private", external_id=external_id, level=level)
        return ProcessingOutcome.EXCLUDED_PRIVATE

    await update_raw_event_processing_status(
        external_id, status=ProcessingState.PENDING, privacy_level=level.value
    )
    logger.info("ingest.classified", external_id=external_id, level=level)
    return ProcessingOutcome.CLASSIFIED
