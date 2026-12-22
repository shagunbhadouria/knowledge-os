"""Phase 5 integration tests against REAL MongoDB, Redis and Neo4j.

Run locally: `docker compose up -d mongodb neo4j redis` then
`pytest -m integration tests/test_phase5_integration.py`. In CI these
run in the `integration-tests` job (mongo:7, neo4j:4.4, redis:7).

Ollama is deliberately unreachable in every test here (patched to
fail): production never has Ollama (Blueprint 5.1), so the keyword
fallback path is the one that must be proven end to end, and the result
must not depend on whether a developer's local llama3 is running.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock

import pytest
from app.auth.jwt_service import issue_token_pair
from app.config import get_settings
from app.database import mongodb, neo4j
from app.database import redis as redis_module
from app.database.mongo_repository import (
    find_raw_event_by_external_id,
    insert_raw_event,
)
from app.ingestion import privacy_classifier
from app.ingestion.lifecycle import start_ingestion, stop_ingestion
from app.ingestion.stream_consumer import StreamConsumer
from app.ingestion.testing_support import make_pdf
from app.shared.constants import (
    INGESTION_CONSUMER_GROUP,
    INGESTION_DEAD_LETTER_STREAM_NAME,
    INGESTION_MAX_DELIVERY_ATTEMPTS,
    INGESTION_STREAM_NAME,
)
from app.shared.limiter import limiter
from app.testing_support import api_client
from pymongo.errors import DuplicateKeyError

pytestmark = pytest.mark.integration

GITHUB_URL = "/api/v1/ingest/github/webhook"
SLACK_URL = "/api/v1/ingest/slack/webhook"


@pytest.fixture(autouse=True)
async def _clean_phase5_state(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Empty raw_events + both streams, recreate index/group, and make
    Ollama unreachable. Runs before every test in this file."""

    from tests.conftest import require_destructive_tests_allowed

    require_destructive_tests_allowed()
    limiter.reset()
    monkeypatch.setattr(
        privacy_classifier,
        "_ask_ollama",
        AsyncMock(side_effect=ConnectionError("ollama not available")),
    )
    await mongodb.get_raw_events_collection().delete_many({})
    client = redis_module.get_client()
    await client.delete(INGESTION_STREAM_NAME, INGESTION_DEAD_LETTER_STREAM_NAME)
    await mongodb.ensure_raw_events_indexes()
    await redis_module.ensure_streams()
    yield


def _github_headers(body: bytes) -> dict[str, str]:
    key = get_settings().github_webhook_secret.encode()
    return {
        "X-Hub-Signature-256": "sha256="
        + hmac.new(key, body, hashlib.sha256).hexdigest(),
        "X-GitHub-Event": "push",
        "X-GitHub-Delivery": "d-1",
        "Content-Type": "application/json",
    }


def _push(sha: str = "abc123", message: str = "Refactor payment retry logic") -> bytes:
    payload = {
        "ref": "refs/heads/main",
        "repository": {"full_name": "acme/payments"},
        "commits": [{"id": sha, "message": message, "author": {"username": "ps2024"}}],
    }
    return json.dumps(payload).encode()


def _slack(text: str) -> tuple[bytes, dict[str, str]]:
    event = {
        "type": "message",
        "user": "U1",
        "text": text,
        "ts": "1700000000.1",
        "channel": "C1",
    }
    body = json.dumps(
        {"type": "event_callback", "event_id": "Ev9", "event": event}
    ).encode()
    stamp = str(int(time.time()))
    secret = get_settings().slack_signing_secret.encode()
    sig = (
        "v0="
        + hmac.new(secret, f"v0:{stamp}:".encode() + body, hashlib.sha256).hexdigest()
    )
    headers = {
        "X-Slack-Signature": sig,
        "X-Slack-Request-Timestamp": stamp,
        "Content-Type": "application/json",
    }
    return body, headers


async def _pending() -> int:
    info = await redis_module.get_client().xpending(
        INGESTION_STREAM_NAME, INGESTION_CONSUMER_GROUP
    )
    return int(info["pending"])


def _consumer(handler: Any = None) -> StreamConsumer:
    kwargs: dict[str, Any] = {
        "retry_idle_ms": 0,
        "block_ms": 50,
        "reclaim_interval_s": 0,
    }
    if handler is None:
        return StreamConsumer(**kwargs)
    return StreamConsumer(handler=handler, **kwargs)


async def test_github_push_reaches_raw_events_within_5_seconds_and_is_classified() -> (
    None
):
    started = time.monotonic()
    async with api_client() as client:
        response = await client.post(
            GITHUB_URL, content=_push(), headers=_github_headers(_push())
        )
    assert response.status_code == 202

    doc = await find_raw_event_by_external_id("github:commit:acme/payments:abc123")
    assert doc is not None and time.monotonic() - started < 5

    assert await _consumer().run_once() == 1

    doc = await find_raw_event_by_external_id("github:commit:acme/payments:abc123")
    assert doc is not None
    assert doc["processing_status"] == "processed"

    # Phase 6 graph write: Source node must exist in Neo4j
    driver = neo4j.get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (s:Source {external_id: $eid}) RETURN s.external_id",
            eid="github:commit:acme/payments:abc123",
        )
        record = await result.single()
        assert (
            record is not None
        ), "Source node must exist in Neo4j after Phase 6 graph write"

    doc = await find_raw_event_by_external_id("github:commit:acme/payments:abc123")
    assert doc is not None
    assert doc["privacy_level"] == "internal_knowledge"  # keyword fallback default
    assert doc["processing_status"] == "processed"  # graph write is Phase 6
    assert await _pending() == 0


async def test_sensitive_content_is_excluded_by_the_consumer() -> None:
    body, headers = _slack("login with password: hunter22 on the staging box")
    async with api_client() as client:
        response = await client.post(SLACK_URL, content=body, headers=headers)
    assert response.status_code == 202

    await _consumer().run_once()

    doc = await find_raw_event_by_external_id("slack:message:C1:1700000000.1")
    assert doc is not None
    assert doc["processing_status"] == "excluded_private"
    assert doc["privacy_level"] == "sensitive_personal"
    assert await _pending() == 0


async def test_event_failing_three_times_lands_in_dead_letter_stream() -> None:
    async with api_client() as client:
        await client.post(GITHUB_URL, content=_push(), headers=_github_headers(_push()))
    failing = AsyncMock(side_effect=RuntimeError("graph write exploded"))
    consumer = _consumer(failing)

    for _ in range(INGESTION_MAX_DELIVERY_ATTEMPTS + 2):
        await consumer.run_once()

    assert failing.await_count == INGESTION_MAX_DELIVERY_ATTEMPTS
    dead = await redis_module.get_client().xrange(INGESTION_DEAD_LETTER_STREAM_NAME)
    assert len(dead) == 1
    assert dead[0][1]["external_id"] == "github:commit:acme/payments:abc123"
    assert await _pending() == 0
    doc = await find_raw_event_by_external_id("github:commit:acme/payments:abc123")
    assert doc is not None and doc["processing_status"] == "failed"
    assert "graph write exploded" in doc["error_message"]


async def test_concurrent_duplicate_deliveries_create_exactly_one_document() -> None:
    body = _push("race1")
    async with api_client() as client:
        responses = await asyncio.gather(
            *(
                client.post(GITHUB_URL, content=body, headers=_github_headers(body))
                for _ in range(8)
            )
        )

    assert {r.status_code for r in responses} == {202}
    count = await mongodb.get_raw_events_collection().count_documents(
        {"external_id": "github:commit:acme/payments:race1"}
    )
    assert count == 1
    assert await redis_module.get_client().xlen(INGESTION_STREAM_NAME) == 1


async def test_raw_events_external_id_index_is_unique() -> None:
    info = await mongodb.get_raw_events_collection().index_information()
    assert info["external_id_1"]["unique"] is True

    kwargs: dict[str, Any] = {
        "source_type": "slack",
        "external_id": "dup-1",
        "raw_payload": {},
        "normalized_event": {"content": "x"},
        "privacy_level": "internal_knowledge",
        "ingested_at": __import__("datetime").datetime.now(__import__("datetime").UTC),
    }
    await insert_raw_event(**kwargs)
    with pytest.raises(DuplicateKeyError):
        await insert_raw_event(**kwargs)


async def test_file_upload_end_to_end_with_real_jwt_and_status() -> None:
    pdf = make_pdf("Paging divides memory into fixed size frames.")
    pair = await issue_token_pair("user-1", "default", "divya@x.com")
    headers = {"Authorization": f"Bearer {pair.access_token}"}
    async with api_client() as client:
        upload = await client.post(
            "/api/v1/ingest/files",
            files={"file": ("os.pdf", pdf, "application/pdf")},
            headers=headers,
        )
        assert upload.status_code == 202
        file_id = upload.json()["data"]["file_id"]

        await _consumer().run_once()
        status = await client.get(f"/api/v1/ingest/status/{file_id}", headers=headers)

    assert file_id == hashlib.sha256(pdf).hexdigest()
    assert status.status_code == 200
    assert status.json()["data"]["status"] == "processed"
    # Phase 6 graph write: Source node must exist in Neo4j
    doc = await find_raw_event_by_external_id(f"file:{file_id}:0")
    assert doc is not None and doc["privacy_level"] == "internal_knowledge"
    # Source node must exist in Neo4j
    driver = neo4j.get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (s:Source {external_id: $eid}) RETURN s.external_id",
            eid=f"file:{file_id}:0",
        )
        record = await result.single()
        assert (
            record is not None
        ), "Source node must exist in Neo4j after Phase 6 graph write"
    assert await _pending() == 0


async def test_lifecycle_bootstraps_and_consumes_then_stops_cleanly() -> None:
    runtime = start_ingestion()
    try:
        async with api_client() as client:
            await client.post(
                GITHUB_URL,
                content=_push("life1"),
                headers=_github_headers(_push("life1")),
            )
        for _ in range(100):
            doc = await find_raw_event_by_external_id(
                "github:commit:acme/payments:life1"
            )
            if (
                doc
                and doc["privacy_level"] == "internal_knowledge"
                and await _pending() == 0
            ):
                if doc.get("normalized_event"):
                    break
            await asyncio.sleep(0.1)
        else:
            pytest.fail("consumer never processed the event")
    finally:
        await stop_ingestion(runtime)
    assert runtime.task.done()
