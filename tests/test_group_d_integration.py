"""Group D backend behaviour tests against REAL MongoDB, Neo4j and Redis.

Run only in CI's integration-tests job (or against a fresh local stack):

    pytest -m integration tests/test_group_d_integration.py

Pytest locally with -m integration is intentionally not run by the agent.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from app.auth.jwt_service import issue_token_pair
from app.config import get_settings
from app.database import mongodb, neo4j
from app.database import redis as redis_module
from app.database.mongo_repository import find_raw_event_by_external_id
from app.graph import classifier
from app.graph import concepts as concepts_module
from app.ingestion import pipeline, privacy_classifier
from app.ingestion.stream_consumer import StreamConsumer
from app.ingestion.testing_support import github_signature, slack_headers
from app.retrieval.confidence_scorer import score_confidence
from app.shared import llm_client
from app.shared.constants import (
    INGESTION_CONSUMER_GROUP,
    INGESTION_DEAD_LETTER_STREAM_NAME,
    INGESTION_MAX_DELIVERY_ATTEMPTS,
    INGESTION_STREAM_NAME,
)
from app.shared.limiter import limiter
from app.testing_support import api_client
from pymongo.errors import PyMongoError

pytestmark = pytest.mark.integration

GITHUB_URL = "/api/v1/ingest/github/webhook"
SLACK_URL = "/api/v1/ingest/slack/webhook"
QUERY_URL = "/api/v1/query"
_DRIFT_URL = "/api/v1/graph/drift/MongoDB"


@pytest.fixture(autouse=True)
async def _clean_group_d_state(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[None]:
    """Empty raw events, streams and graph; force the keyword privacy path."""

    from tests.conftest import require_destructive_tests_allowed

    require_destructive_tests_allowed()
    limiter.reset()
    monkeypatch.setattr(
        privacy_classifier,
        "_ask_ollama",
        AsyncMock(side_effect=ConnectionError("ollama not available")),
    )
    await mongodb.get_raw_events_collection().delete_many({})
    await mongodb.get_embeddings_collection().delete_many({})
    client = redis_module.get_client()
    await client.delete(INGESTION_STREAM_NAME, INGESTION_DEAD_LETTER_STREAM_NAME)
    await mongodb.ensure_raw_events_indexes()
    await redis_module.ensure_streams()
    driver = neo4j.get_driver()
    async with driver.session() as session:
        await session.run("MATCH (n) DETACH DELETE n")
    limiter.reset()
    yield


def _slack_body(
    text: str, *, ts: str, channel: str, user: str = "Priya Sharma"
) -> bytes:
    import json

    return json.dumps(
        {
            "type": "event_callback",
            "event_id": f"Ev{ts}",
            "event": {
                "type": "message",
                "user": user,
                "text": text,
                "ts": ts,
                "channel": channel,
            },
        }
    ).encode()


async def _post_slack(
    client: Any,
    text: str,
    *,
    ts: str,
    channel: str,
    user: str = "Priya Sharma",
) -> Any:
    body = _slack_body(text, ts=ts, channel=channel, user=user)
    return await client.post(SLACK_URL, content=body, headers=slack_headers(body))


def _github_body(sha: str, message: str) -> bytes:
    import json

    return json.dumps(
        {
            "ref": "refs/heads/main",
            "repository": {"full_name": "acme/payments"},
            "commits": [
                {
                    "id": sha,
                    "message": message,
                    "author": {"username": "ps2024"},
                }
            ],
        }
    ).encode()


def _github_headers(
    body: bytes, *, delivery: str, secret: str | None = None
) -> dict[str, str]:
    return {
        "X-Hub-Signature-256": github_signature(body, secret),
        "X-GitHub-Event": "push",
        "X-GitHub-Delivery": delivery,
        "Content-Type": "application/json",
    }


def _consumer() -> StreamConsumer:
    return StreamConsumer(retry_idle_ms=0, block_ms=50, reclaim_interval_s=0)


async def _auth_headers() -> dict[str, str]:
    pair = await issue_token_pair("user-1", "default", "a@b.com")
    return {"Authorization": f"Bearer {pair.access_token}"}


async def _labels() -> dict[str, int]:
    driver = neo4j.get_driver()
    counts: dict[str, int] = {}
    async with driver.session() as session:
        for label in ("Source", "Concept", "Entity", "Decision", "Contradiction"):
            record = await (
                await session.run(f"MATCH (n:{label}) RETURN count(n) AS c")
            ).single()
            counts[label] = int(record["c"]) if record else 0
        total = await (await session.run("MATCH (n) RETURN count(n) AS c")).single()
        counts["All"] = int(total["c"]) if total else 0
    return counts


async def test_d1_contradiction_links_both_sources_and_lowers_confidence() -> None:
    ts_base = time.time()
    ts1, ts2 = f"{ts_base:.6f}", f"{ts_base + 1:.6f}"
    channel = "C_PAYMENTS"
    ext1 = f"slack:message:{channel}:{ts1}"
    ext2 = f"slack:message:{channel}:{ts2}"
    headers = await _auth_headers()

    async with api_client() as client:
        first = await _post_slack(
            client, "we use PostgreSQL for payments", ts=ts1, channel=channel
        )
        assert first.status_code == 202
        assert await _consumer().run_once() == 1

        before = await client.post(
            QUERY_URL,
            json={"question": "Which database do we use for payments?"},
            headers=headers,
        )
        assert before.status_code == 200
        confidence_before = float(before.json()["data"]["confidence"])

        second = await _post_slack(
            client, "we use MongoDB for payments", ts=ts2, channel=channel
        )
        assert second.status_code == 202
        assert await _consumer().run_once() == 1

    driver = neo4j.get_driver()
    async with driver.session() as session:
        records = await (
            await session.run(
                "MATCH (x:Contradiction)-[r:CONTRADICTS]->(c:Concept) "
                "MATCH (c)-[:MENTIONED_IN]->(s:Source) "
                "RETURN x.type AS type, x.description AS description, "
                "collect(DISTINCT c.name) AS concepts, "
                "collect(DISTINCT s.external_id) AS sources"
            )
        ).data()

    assert len(records) == 1
    record = records[0]
    assert record["type"] == "direct_factual"
    assert set(record["sources"]) == {ext1, ext2}
    assert "payments" in record["concepts"]
    assert "PostgreSQL" in record["description"]
    assert "MongoDB" in record["description"]

    async with api_client() as client:
        after = await client.post(
            QUERY_URL,
            json={"question": "Which database do we use for payments?"},
            headers=headers,
        )
    assert after.status_code == 200
    confidence_after = float(after.json()["data"]["confidence"])

    assert confidence_before == 0.6
    # Blueprint 8.5: conflicting sources do not corroborate, so one of two
    # sources counts: 1 supporting source = 0.6, times (1 - 0.15) = 0.51.
    assert confidence_after == 0.51
    assert confidence_after < confidence_before
    assert confidence_after < score_confidence(source_count=2)


async def test_d2_drift_true_for_two_states_and_false_for_same_state() -> None:
    old_ts = str(datetime(2026, 1, 1, 12, 0, tzinfo=UTC).timestamp())
    new_ts = str(datetime(2026, 6, 1, 12, 0, tzinfo=UTC).timestamp())
    async with api_client() as client:
        old = await _post_slack(
            client,
            "We decided to use MongoDB for analytics.",
            ts=old_ts,
            channel="C_DRIFT",
        )
        new = await _post_slack(
            client,
            "We decided we no longer use MongoDB for analytics.",
            ts=new_ts,
            channel="C_DRIFT",
        )
        assert old.status_code == 202 and new.status_code == 202
    assert await _consumer().run_once() == 2

    headers = await _auth_headers()
    async with api_client() as client:
        drifted = await client.get(
            _DRIFT_URL,
            params={
                "from": "2026-02-01T00:00:00Z",
                "to": "2026-07-01T00:00:00Z",
            },
            headers=headers,
        )
        same = await client.get(
            _DRIFT_URL,
            params={
                "from": "2026-01-02T00:00:00Z",
                "to": "2026-01-15T00:00:00Z",
            },
            headers=headers,
        )

    assert drifted.status_code == 200
    body = drifted.json()["data"]
    assert body["drift_detected"] is True
    assert body["summary"] == (
        "closed: We decided to use MongoDB for analytics.; "
        "newly_appearing: We decided we no longer use MongoDB for analytics."
    )
    assert len(body["changes"]) == 2
    assert all(
        change["change"] in {"closed", "newly_appearing"} for change in body["changes"]
    )
    assert all(change["label"] for change in body["changes"])
    by_change = {change["change"]: change for change in body["changes"]}
    assert by_change["closed"]["label"] == "We decided to use MongoDB for analytics."
    assert (
        by_change["newly_appearing"]["label"]
        == "We decided we no longer use MongoDB for analytics."
    )

    assert same.status_code == 200
    same_body = same.json()["data"]
    assert same_body["drift_detected"] is False
    assert same_body["summary"] == "no changes"
    assert same_body["changes"] == []


async def test_d3_sensitive_hr_message_never_reaches_graph_or_nvidia(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "allow_external_llm_without_ollama", True)
    monkeypatch.setattr(settings, "nvidia_api_key", "test-key")
    nvidia = AsyncMock(
        side_effect=AssertionError("NVIDIA must not be called for private content")
    )
    monkeypatch.setattr(classifier, "chat_completion", nvidia)
    monkeypatch.setattr(concepts_module, "chat_completion", nvidia)
    monkeypatch.setattr(llm_client, "chat_completion", nvidia)

    text = (
        "Priya Sharma performance review: termination letter, salary details "
        "and her medical diagnosis from the medical record."
    )
    ts = f"{time.time():.6f}"
    channel = "C_PRIVATE"
    external_id = f"slack:message:{channel}:{ts}"
    async with api_client() as client:
        response = await _post_slack(
            client, text, ts=ts, channel=channel, user="Priya Sharma"
        )
    assert response.status_code == 202
    assert await _consumer().run_once() == 1

    doc = await find_raw_event_by_external_id(external_id)
    assert doc is not None
    assert doc["processing_status"] == "excluded_private"
    assert doc["privacy_level"] == "hr_matter"
    nvidia.assert_not_awaited()

    driver = neo4j.get_driver()
    async with driver.session() as session:
        record = await (
            await session.run(
                "MATCH (n) UNWIND keys(n) AS k WITH n, k "
                "WHERE any(s IN ['medical', 'salary', 'termination'] "
                "WHERE toString(n[k]) CONTAINS s) RETURN count(DISTINCT n) AS c"
            )
        ).single()
        total = await (await session.run("MATCH (n) RETURN count(n) AS c")).single()
    assert record is not None and record["c"] == 0
    assert total is not None and total["c"] == 0


async def test_d4_duplicate_webhook_delivery_creates_no_second_node() -> None:
    sha = "dup-sha-1"
    body = _github_body(sha, "We decided to move the payments service to MongoDB.")
    headers = _github_headers(body, delivery="dup-1")
    async with api_client() as client:
        first = await client.post(GITHUB_URL, content=body, headers=headers)
        second = await client.post(GITHUB_URL, content=body, headers=headers)
        third = await client.post(GITHUB_URL, content=body, headers=headers)

    assert first.status_code == 202 and second.status_code == 202
    assert first.json()["data"]["queued"] is True
    assert second.json()["data"]["queued"] is False
    assert first.json()["data"]["event_id"] == second.json()["data"]["event_id"]
    assert third.json()["data"]["queued"] is False

    assert await _consumer().run_once() == 1
    # A replay after processing must not create a second stream entry either.
    async with api_client() as client:
        fourth = await client.post(GITHUB_URL, content=body, headers=headers)
    assert fourth.status_code == 202
    assert fourth.json()["data"]["queued"] is False
    assert await _consumer().run_once() == 0

    first_counts = await _labels()
    assert first_counts["Source"] == 1
    assert first_counts["Concept"] == 1
    assert first_counts["Decision"] == 1
    assert first_counts["Entity"] == 1
    raw = await mongodb.get_raw_events_collection().count_documents(
        {"external_id": f"github:commit:acme/payments:{sha}"}
    )
    assert raw == 1


async def test_d5_bad_signature_and_stale_slack_timestamp_return_401() -> None:
    body = _github_body("bad-sig", "We decided to use MongoDB.")
    bad_github = await _post_github_bad_signature(body)
    stale_ts = int(time.time()) - 301
    stale_body = _slack_body(
        "we use PostgreSQL for payments",
        ts=f"{time.time():.6f}",
        channel="C_STALE",
    )
    async with api_client() as client:
        slack_response = await client.post(
            SLACK_URL,
            content=stale_body,
            headers=slack_headers(stale_body, ts=stale_ts),
        )

    assert bad_github.status_code == 401
    assert bad_github.json()["error"]["code"] == "INVALID_SIGNATURE"
    assert slack_response.status_code == 401
    assert slack_response.json()["error"]["code"] == "INVALID_SIGNATURE"
    assert await mongodb.get_raw_events_collection().count_documents({}) == 0


async def _post_github_bad_signature(body: bytes) -> Any:
    headers = _github_headers(body, delivery="bad-1", secret="wrong-secret")
    async with api_client() as client:
        return await client.post(GITHUB_URL, content=body, headers=headers)


async def test_d5_rate_limit_returns_429_with_retry_after() -> None:
    headers = await _auth_headers()
    params = {"from": "2026-01-01T00:00:00Z", "to": "2026-01-02T00:00:00Z"}
    async with api_client() as client:
        for _ in range(30):
            allowed = await client.get(_DRIFT_URL, params=params, headers=headers)
            assert allowed.status_code == 200
        limited = await client.get(_DRIFT_URL, params=params, headers=headers)

    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMIT"
    assert int(limited.headers["Retry-After"]) >= 1


async def test_d6_mongo_failure_does_not_stop_consumer_and_dead_letters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sha = "mongo-fail"
    external_id = f"github:commit:acme/payments:{sha}"
    body = _github_body(sha, "We decided to use MongoDB for analytics.")
    async with api_client() as client:
        accepted = await client.post(
            GITHUB_URL,
            content=body,
            headers=_github_headers(body, delivery="dlq-1"),
        )
    assert accepted.status_code == 202

    real_find = pipeline.find_raw_event_by_id
    failing = AsyncMock(side_effect=PyMongoError("mongo down during processing"))
    monkeypatch.setattr(pipeline, "find_raw_event_by_id", failing)
    consumer = _consumer()

    for _ in range(INGESTION_MAX_DELIVERY_ATTEMPTS + 2):
        handled = await consumer.run_once()
        assert isinstance(handled, int)

    assert failing.await_count == INGESTION_MAX_DELIVERY_ATTEMPTS
    dead = await redis_module.get_client().xrange(INGESTION_DEAD_LETTER_STREAM_NAME)
    assert len(dead) == 1
    fields = dead[0][1]
    assert fields["external_id"] == external_id
    assert fields["attempts"] == str(INGESTION_MAX_DELIVERY_ATTEMPTS)
    assert "mongo down during processing" in fields["error"]
    doc = await find_raw_event_by_external_id(external_id)
    assert doc is not None and doc["processing_status"] == "failed"
    pending = await redis_module.get_client().xpending(
        INGESTION_STREAM_NAME, INGESTION_CONSUMER_GROUP
    )
    assert int(pending["pending"]) == 0

    # Restore MongoDB and prove the same consumer still processes new events.
    monkeypatch.setattr(pipeline, "find_raw_event_by_id", real_find)
    second_sha = "after-dlq"
    second_body = _github_body(second_sha, "We decided to use MongoDB for analytics.")
    async with api_client() as client:
        second = await client.post(
            GITHUB_URL,
            content=second_body,
            headers=_github_headers(second_body, delivery="after-dlq"),
        )
    assert second.status_code == 202
    assert await consumer.run_once() == 1
    second_doc = await find_raw_event_by_external_id(
        f"github:commit:acme/payments:{second_sha}"
    )
    assert second_doc is not None and second_doc["processing_status"] == "processed"
