"""HTTP-level tests for the GitHub webhook route: HMAC enforcement,
envelopes, dedup, garbage bodies, queue outage. Slack and file/status
routes live in test_ingestion_slack.py / test_ingestion_files.py
(R-16 split). Real signatures, real repository code over in-memory fakes."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.database import redis as redis_module
from app.ingestion.testing_support import (
    FakeRawEventsCollection,
    github_signature,
)
from app.shared.constants import (
    INGESTION_STREAM_NAME,
)
from app.shared.limiter import limiter
from app.testing_support import api_client


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    limiter.reset()


GITHUB_URL = "/api/v1/ingest/github/webhook"


def _push_body(*shas: str) -> bytes:
    commits = [{"id": sha, "message": f"commit {sha}"} for sha in shas]
    payload = {"repository": {"full_name": "acme/p"}, "ref": "main", "commits": commits}
    return json.dumps(payload).encode()


async def _post_github(client: Any, body: bytes, event: str = "push") -> Any:
    return await client.post(
        GITHUB_URL,
        content=body,
        headers={
            "X-Hub-Signature-256": github_signature(body),
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": "delivery-1",
            "Content-Type": "application/json",
        },
    )


async def _stream_len() -> int:
    from app.database import redis as redis_module

    return int(await redis_module.get_client().xlen(INGESTION_STREAM_NAME))


async def test_github_push_is_accepted_stored_and_queued(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    async with api_client() as client:
        response = await _post_github(client, _push_body("a1", "b2"))

    assert response.status_code == 202
    body = response.json()
    assert body["success"] is True and body["error"] is None
    assert body["data"]["queued"] is True
    assert body["meta"]["version"] == "v1"
    assert {d["external_id"] for d in _raw_events.docs} == {
        "github:commit:acme/p:a1",
        "github:commit:acme/p:b2",
    }
    assert body["data"]["event_id"] == str(_raw_events.docs[0]["_id"])
    assert await _stream_len() == 2


async def test_github_invalid_signature_is_rejected_and_nothing_is_stored(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    body = _push_body("a1")
    async with api_client() as client:
        response = await client.post(
            GITHUB_URL,
            content=body,
            headers={
                "X-Hub-Signature-256": github_signature(body, secret="wrong-secret"),
                "X-GitHub-Event": "push",
            },
        )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_SIGNATURE"
    assert _raw_events.docs == [] and await _stream_len() == 0


async def test_github_missing_signature_is_rejected(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    async with api_client() as client:
        response = await client.post(
            GITHUB_URL, content=_push_body("a1"), headers={"X-GitHub-Event": "push"}
        )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_SIGNATURE"
    assert _raw_events.docs == []


async def test_github_body_tampered_after_signing_is_rejected(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    signed = _push_body("a1")
    async with api_client() as client:
        response = await client.post(
            GITHUB_URL,
            content=_push_body("evil"),
            headers={
                "X-Hub-Signature-256": github_signature(signed),
                "X-GitHub-Event": "push",
            },
        )
    assert response.status_code == 401 and _raw_events.docs == []


async def test_github_duplicate_delivery_creates_no_duplicate_document(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    async with api_client() as client:
        first = await _post_github(client, _push_body("a1"))
        second = await _post_github(client, _push_body("a1"))

    assert first.json()["data"]["queued"] is True
    assert second.status_code == 202 and second.json()["data"]["queued"] is False
    assert second.json()["data"]["event_id"] == first.json()["data"]["event_id"]
    assert len(_raw_events.docs) == 1 and await _stream_len() == 1


async def test_github_ping_and_unsupported_events_are_acknowledged_not_queued(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    async with api_client() as client:
        ping = await _post_github(
            client, b'{"zen": "Keep it logically awesome."}', "ping"
        )
        star = await _post_github(client, b'{"action": "created"}', "star")

    for response in (ping, star):
        assert response.status_code == 202
        assert response.json()["data"] == {"event_id": "delivery-1", "queued": False}
    assert _raw_events.docs == []


async def test_github_validly_signed_garbage_body_is_a_400_not_a_500(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    async with api_client() as client:
        not_json = await _post_github(client, b"this is not json")
        not_object = await _post_github(client, b"[1, 2, 3]")
    for response in (not_json, not_object):
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_github_queue_outage_returns_503_envelope(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    """Deterministic outage: the publish itself fails. (An earlier
    version relied on nothing listening on localhost:6379, which fails
    on any machine that happens to run a Redis there.)"""

    outage = AsyncMock(side_effect=RedisConnectionError("queue down"))
    with patch.object(redis_module.get_client(), "xadd", new=outage):
        async with api_client() as client:
            response = await _post_github(client, _push_body("a1"))

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert _raw_events.docs[0]["processing_status"] == "failed"
