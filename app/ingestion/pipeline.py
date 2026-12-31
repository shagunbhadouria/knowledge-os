"""Per-event processing run by the stream consumer (Blueprint 2.7).

Phase 5 stopped after privacy classification. Phase 6 plugs the graph in
here, exactly where this module's Phase 5 docstring said it would go.

Order is deliberate and locked by Blueprint 2.7:
    privacy -> entity resolution -> classification -> graph write
Privacy first because sensitive content must never reach the graph or an
external classifier. Entity resolution before the write because the write
needs to know which canonical Entity owns the AUTHORED/EXPERTISE_IN edges.
Classification before the write because the message type decides which
nodes are created (Decision, Question) and how much expertise it earns.

Idempotent by design: the consumer may deliver the same message twice after
a crash before XACK. Re-running on a processed event short-circuits on the
status check; re-running after a partial failure is safe because the graph
write is idempotent on Source.external_id (Phase 6b).

Neo4j failures are NOT swallowed. They propagate so the consumer retries and
eventually dead-letters (R-88), and the event stays out of "processed"
instead of being silently lost.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Any, Protocol

from pydantic import ValidationError

from app.config import get_settings
from app.database.mongo_repository import (
    find_raw_event_by_id as find_raw_event_by_id,
)
from app.database.mongo_repository import (
    update_raw_event_processing_status as update_raw_event_processing_status,
)
from app.entity_resolution import review_queue
from app.entity_resolution.resolver import ResolutionDecision, resolve_entity
from app.graph.classifier import Classification, classify_message
from app.graph.writer import (
    GraphWriteResult,
    extract_concepts,
    neo4j_node_ids,
    write_event,
)
from app.ingestion.privacy_classifier import (
    EXCLUDED_PRIVACY_LEVELS,
    classify_privacy,
    ollama_available,
)
from app.shared.errors import NotFoundError
from app.shared.event_schema import PrivacyLevel, ProcessingState, UnifiedEvent
from app.shared.logger import get_logger

logger = get_logger(__name__)

_FINISHED_STATES = frozenset(
    {ProcessingState.PROCESSED, ProcessingState.EXCLUDED_PRIVATE}
)

ClassifierFn = Callable[[UnifiedEvent], Awaitable[Classification]]


class AuthorResolverFn(Protocol):
    async def __call__(
        self, event: UnifiedEvent, *, skip_llm: bool = False
    ) -> str | None: ...


GraphWriterFn = Callable[..., Awaitable[GraphWriteResult]]


class ProcessingOutcome(StrEnum):
    EXCLUDED_PRIVATE = "excluded_private"
    CLASSIFIED = "classified"
    PROCESSED = "processed"
    ALREADY_DONE = "already_done"


async def _default_classify(
    event: UnifiedEvent, *, skip_llm: bool = False
) -> Classification:
    return await classify_message(
        event.content, source_type=event.source_type, skip_llm=skip_llm
    )


async def _default_resolve_author(
    event: UnifiedEvent, *, skip_llm: bool = False
) -> str | None:
    """Resolve the author to a canonical Entity name.

    AUTO_MERGE returns the canonical name. A REVIEW-band result is queued for
    a human and the author string is used unchanged for now — creating a
    provisional Entity rather than guessing, which is the whole point of the
    review band. No author means no identity to resolve.
    """

    if not event.author:
        return None

    concepts = await extract_concepts(event, skip_llm=skip_llm)
    resolution = await resolve_entity(event.author, event_concepts=concepts)
    if resolution.decision is ResolutionDecision.AUTO_MERGE:
        canonical = resolution.matched_canonical_name or event.author
        if canonical != event.author:
            from app.entity_resolution import merge_undo

            await merge_undo.record_merge(
                kept_canonical_name=canonical,
                merged_canonical_name=event.author,
                merge_confidence=resolution.confidence,
                resolution_stage=resolution.deciding_stage.value,
            )
        return canonical
    if resolution.decision is ResolutionDecision.REVIEW:
        await review_queue.enqueue(resolution)
    return event.author


async def _default_write(
    event: UnifiedEvent,
    classification: Classification,
    canonical_entity: str | None,
    privacy_level: str | None = None,
    skip_llm: bool = False,
    unvetted: bool = False,
) -> GraphWriteResult:
    return await write_event(
        event,
        classification=classification,
        canonical_entity=canonical_entity,
        privacy_level=privacy_level,
        skip_llm=skip_llm,
        unvetted=unvetted,
    )


async def _invalidate_cache() -> None:
    try:
        from app.database.redis import get_client as _get_redis_client
        from app.query.cache import invalidate_query_cache

        await invalidate_query_cache(_get_redis_client())
    except Exception:
        logger.warning("ingest.cache_invalidation_skipped", exc_info=True)


async def _run_stages(
    event: UnifiedEvent,
    level: PrivacyLevel,
    skip_external_calls: bool,
    classify: ClassifierFn | None,
    resolve_author: AuthorResolverFn | None,
    write: GraphWriterFn | None,
    *,
    unvetted: bool = False,
) -> tuple[Classification, GraphWriteResult]:
    """Run the classify -> resolve -> write stages."""

    if classify is None:
        classification = await _default_classify(event, skip_llm=skip_external_calls)
    else:
        classification = await classify(event)
    canonical_entity = await (resolve_author or _default_resolve_author)(
        event, skip_llm=skip_external_calls
    )
    if write is None:
        result = await _default_write(
            event,
            classification,
            canonical_entity,
            privacy_level=level.value,
            skip_llm=skip_external_calls,
            unvetted=unvetted,
        )
    else:
        result = await write(
            event,
            classification,
            canonical_entity,
            privacy_level=level.value,
            skip_llm=skip_external_calls,
            unvetted=unvetted,
        )
    return classification, result


async def _mark_processed(
    external_id: str,
    level: PrivacyLevel,
    classification: Classification,
    result: GraphWriteResult,
    *,
    unvetted: bool = False,
) -> None:
    created_node_ids = neo4j_node_ids(result)
    await update_raw_event_processing_status(
        external_id,
        status=ProcessingState.PROCESSED,
        privacy_level=level.value,
        unvetted=unvetted,
        neo4j_node_ids=created_node_ids,
    )
    await _invalidate_cache()
    logger.info(
        "ingest.processed",
        external_id=external_id,
        level=level,
        message_type=classification.message_type,
        method=classification.method,
        source_created=result.source_created,
        neo4j_nodes=len(created_node_ids),
    )


def _external_calls_allowed_without_ollama(level: PrivacyLevel) -> bool:
    """Whether NVIDIA may run when the local Ollama check did not answer.

    Only when the operator opted in AND the keyword layer did not mark the
    event sensitive or HR. Those levels never reach this point, but the
    check is repeated here so the rule is local to this decision.
    """

    if level in EXCLUDED_PRIVACY_LEVELS:
        return False
    return get_settings().allow_external_llm_without_ollama


async def _privacy_gate(doc: dict[str, Any]) -> tuple[str, PrivacyLevel, bool, bool]:
    """Classify privacy and return (external_id, level, unvetted, skip_llm)."""

    external_id = str(doc["external_id"])
    level = await classify_privacy(str(doc["normalized_event"]["content"]))
    unvetted = not ollama_available()
    skip = unvetted and not _external_calls_allowed_without_ollama(level)
    return external_id, level, unvetted, skip


async def _exclude_private(
    external_id: str, level: PrivacyLevel, unvetted: bool
) -> ProcessingOutcome:
    await update_raw_event_processing_status(
        external_id,
        status=ProcessingState.EXCLUDED_PRIVATE,
        privacy_level=level.value,
        unvetted=unvetted,
    )
    logger.info("ingest.excluded_private", external_id=external_id, level=level)
    return ProcessingOutcome.EXCLUDED_PRIVATE


async def process_raw_event(
    raw_event_id: str,
    *,
    classify: ClassifierFn | None = None,
    resolve_author: AuthorResolverFn | None = None,
    write: GraphWriterFn | None = None,
) -> ProcessingOutcome:
    """Classify privacy, resolve identity, classify, write the graph."""

    doc = await find_raw_event_by_id(raw_event_id)
    if doc is None:
        raise NotFoundError(f"raw_events document {raw_event_id} not found.")
    if doc.get("processing_status") in _FINISHED_STATES:
        return ProcessingOutcome.ALREADY_DONE

    external_id, level, unvetted, skip_external_calls = await _privacy_gate(doc)
    if level in EXCLUDED_PRIVACY_LEVELS:
        return await _exclude_private(external_id, level, unvetted)

    try:
        event = UnifiedEvent.model_validate(doc["normalized_event"])
    except ValidationError as exc:
        await update_raw_event_processing_status(
            external_id,
            status=ProcessingState.FAILED,
            error_message=str(exc),
        )
        raise
    if skip_external_calls:
        logger.info(
            "privacy.external_calls_skipped_for_event",
            external_id=external_id,
            reason="ollama_unavailable",
        )

    classification, result = await _run_stages(
        event,
        level,
        skip_external_calls,
        classify,
        resolve_author,
        write,
        unvetted=unvetted,
    )
    await _mark_processed(external_id, level, classification, result, unvetted=unvetted)
    return ProcessingOutcome.PROCESSED
