"""HTTP-level tests for the Slack webhook route: signing secret, URL
verification challenge, replay protection, noise filtering, dedup."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest

from app.ingestion.testing_support import (
    FakeRawEventsCollection,
    slack_headers,
)
from app.shared.constants import (
    INGESTION_STREAM_NAME,
)
from app.shared.limiter import limiter
from app.testing_support import api_client


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    limiter.reset()


SLACK_URL = "/api/v1/ingest/slack/webhook"


async def _stream_len() -> int:
    from app.database import redis as redis_module

    return int(await redis_module.get_client().xlen(INGESTION_STREAM_NAME))


def _slack_message_body(text: str = "we decided to use JWT", **extra: Any) -> bytes:
    event = {
        "type": "message",
        "user": "U1",
        "text": text,
        "ts": "1700000000.000100",
        "channel": "C1",
        **extra,
    }
    return json.dumps(
        {"type": "event_callback", "event_id": "Ev1", "event": event}
    ).encode()


async def test_slack_url_verification_returns_bare_challenge(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    body = json.dumps({"type": "url_verification", "challenge": "abc123"}).encode()
    async with api_client() as client:
        response = await client.post(
            SLACK_URL, content=body, headers=slack_headers(body)
        )

    assert response.status_code == 200
    assert response.json() == {"challenge": "abc123"}  # no envelope: Slack needs this
    assert _raw_events.docs == []


async def test_slack_challenge_without_valid_signature_is_rejected(
    _fake_redis: None,
) -> None:
    body = json.dumps({"type": "url_verification", "challenge": "abc123"}).encode()
    headers = slack_headers(body)
    headers["X-Slack-Signature"] = "v0=" + "0" * 64
    async with api_client() as client:
        response = await client.post(SLACK_URL, content=body, headers=headers)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_SIGNATURE"


async def test_slack_message_is_accepted_stored_and_queued(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    body = _slack_message_body()
    async with api_client() as client:
        response = await client.post(
            SLACK_URL, content=body, headers=slack_headers(body)
        )

    assert response.status_code == 202
    assert response.json()["success"] is True
    assert response.json()["data"]["queued"] is True
    (doc,) = _raw_events.docs
    assert doc["external_id"] == "slack:message:C1:1700000000.000100"
    assert doc["normalized_event"]["content"] == "we decided to use JWT"
    assert await _stream_len() == 1


async def test_slack_retry_delivery_is_deduplicated(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    body = _slack_message_body()
    async with api_client() as client:
        await client.post(SLACK_URL, content=body, headers=slack_headers(body))
        retry = await client.post(SLACK_URL, content=body, headers=slack_headers(body))
    assert retry.json()["data"]["queued"] is False
    assert len(_raw_events.docs) == 1 and await _stream_len() == 1


async def test_slack_bot_message_is_acknowledged_but_not_ingested(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    body = _slack_message_body(bot_id="B1")
    async with api_client() as client:
        response = await client.post(
            SLACK_URL, content=body, headers=slack_headers(body)
        )
    assert response.status_code == 202
    assert response.json()["data"] == {"event_id": "Ev1", "queued": False}
    assert _raw_events.docs == []


async def test_slack_stale_timestamp_replay_is_rejected(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    body = _slack_message_body()
    stale = int(time.time()) - 3600
    async with api_client() as client:
        response = await client.post(
            SLACK_URL, content=body, headers=slack_headers(body, ts=stale)
        )
    assert response.status_code == 401 and _raw_events.docs == []
