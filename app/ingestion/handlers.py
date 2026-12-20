"""Ingestion request handlers (Rule R-48 layer 2). Routes verify the
caller and hand raw bytes here; this module parses, normalises, stores
and publishes. No FastAPI types except the JSON challenge reply.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from app.config import get_settings
from app.database.mongo_repository import (
    find_raw_event_by_id,
    find_raw_events_by_external_id_prefix,
)
from app.ingestion.file_extractor import extract_text, file_hash
from app.ingestion.normaliser import (
    normalise_file,
    normalise_github_event,
    normalise_slack_event,
)
from app.ingestion.service import ingest_events
from app.ingestion.slack_users import resolve_slack_author
from app.shared.errors import NotFoundError, ValidationError
from app.shared.event_schema import ProcessingState
from app.shared.schemas import (
    FileUploadAcceptedResponse,
    IngestAcceptedResponse,
    IngestStatusResponse,
)

_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
_FILE_STATUS_QUEUED = "queued"


def _parse_json_object(body: bytes) -> dict[str, Any]:
    """Parse a webhook body that has already passed signature checks."""

    try:
        parsed = json.loads(body)
    except ValueError as exc:
        raise ValidationError("Request body is not valid JSON.") from exc
    if not isinstance(parsed, dict):
        raise ValidationError("Request body must be a JSON object.")
    return parsed


async def handle_github_delivery(
    body: bytes, *, event_type: str, delivery_id: str
) -> IngestAcceptedResponse:
    """One verified GitHub delivery. Unsupported event types (including
    GitHub's 'ping') are acknowledged but not queued, so GitHub does not
    mark the webhook as failing."""

    payload = _parse_json_object(body)
    now = datetime.now(UTC)
    events = normalise_github_event(event_type, payload, received_at=now)
    result = await ingest_events(events, payload, received_at=now)
    if result is None:
        return IngestAcceptedResponse(event_id=delivery_id or "ignored", queued=False)
    return IngestAcceptedResponse(event_id=result.event_id, queued=result.queued)


async def handle_slack_callback(
    payload: dict[str, Any],
) -> IngestAcceptedResponse:
    """One verified Slack event_callback. Messages from bots, system
    subtypes and empty text are acknowledged but not queued."""

    now = datetime.now(UTC)
    event = normalise_slack_event(payload, received_at=now)
    if event is not None and event.author:
        settings = get_settings()
        mapped_author = await resolve_slack_author(
            event.author,
            token=settings.slack_bot_token,
            user_map=settings.slack_user_map,
        )
        event = event.model_copy(update={"author": mapped_author})
    result = await ingest_events([event] if event else [], payload, received_at=now)
    if result is None:
        return IngestAcceptedResponse(
            event_id=str(payload.get("event_id", "ignored")), queued=False
        )
    return IngestAcceptedResponse(event_id=result.event_id, queued=result.queued)


def parse_slack_body(body: bytes) -> dict[str, Any]:
    return _parse_json_object(body)


async def handle_file_upload(
    filename: str, content: bytes, *, uploader: str
) -> FileUploadAcceptedResponse:
    """Validate, extract, chunk, store and publish an uploaded file.
    file_id is the SHA-256 of the bytes: re-uploading the same file maps
    to the same chunk external_ids and is deduplicated, not doubled."""

    text = extract_text(filename, content)
    digest = file_hash(content)
    now = datetime.now(UTC)
    events = normalise_file(
        filename=filename, text=text, digest=digest, uploader=uploader, received_at=now
    )
    await ingest_events(events, {}, received_at=now)
    return FileUploadAcceptedResponse(file_id=digest, status=_FILE_STATUS_QUEUED)


def _aggregate_status(docs: list[dict[str, Any]]) -> IngestStatusResponse:
    """Collapse several raw_events (one per file chunk) to one status:
    failed beats pending beats processed; all-private stays private."""

    statuses = {d.get("processing_status") for d in docs}
    if ProcessingState.FAILED in statuses:
        status = ProcessingState.FAILED
    elif ProcessingState.PENDING in statuses:
        status = ProcessingState.PENDING
    elif statuses == {ProcessingState.EXCLUDED_PRIVATE}:
        status = ProcessingState.EXCLUDED_PRIVATE
    else:
        status = ProcessingState.PROCESSED
    errors = [d["error_message"] for d in docs if d.get("error_message")]
    return IngestStatusResponse(
        status=status.value,
        neo4j_nodes_created=sum(len(d.get("neo4j_node_ids") or []) for d in docs),
        error_message=errors[0] if errors else None,
    )


async def get_ingest_status(event_id: str) -> IngestStatusResponse:
    """event_id is a raw_events _id (webhook responses) or a file_id
    (SHA-256, upload responses). Raises NotFoundError for neither."""

    if _SHA256_HEX.match(event_id):
        docs = await find_raw_events_by_external_id_prefix(f"file:{event_id}:")
    else:
        doc = await find_raw_event_by_id(event_id)
        docs = [doc] if doc else []
    if not docs:
        raise NotFoundError(f"No ingestion event found for '{event_id}'.")
    return _aggregate_status(docs)
