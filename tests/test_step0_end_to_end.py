"""Step 0 end-to-end test: webhook -> consumer -> query -> cited answer.

This is the one test the fix plan says to write FIRST. It proves the core
loop works: an event is ingested, written to the graph, retrieved, and the
answer cites it.

Run locally (needs real Neo4j, MongoDB and Redis):

    docker compose up -d mongodb neo4j redis
    pytest -m integration tests/test_step0_end_to_end.py

The plan says this test fails now and passes when Phases 6 and 7 are
fixed. It is deliberately strict: a passing answer must cite the concept
that came from the ingested event, not just return any list.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock

import pytest
from app.auth.jwt_service import issue_token_pair
from app.config import get_settings
from app.database import mongodb, neo4j
from app.database import redis as redis_module
from app.ingestion import privacy_classifier
from app.ingestion.stream_consumer import StreamConsumer
from app.shared.constants import (
    INGESTION_DEAD_LETTER_STREAM_NAME,
    INGESTION_STREAM_NAME,
)
from app.shared.limiter import limiter
from app.testing_support import api_client

pytestmark = pytest.mark.integration

GITHUB_URL = "/api/v1/ingest/github/webhook"
QUERY_URL = "/api/v1/query"

#: The concept the ingested event is about. The answer must cite it.
_CONCEPT = "MongoDB"
_SHA = "step0sha"
_EXTERNAL_ID = f"github:commit:acme/payments:{_SHA}"


@pytest.fixture(autouse=True)
async def _clean_step0_state(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Empty raw_events, both streams, the graph and embeddings.

    Ollama is patched to fail so the keyword privacy fallback runs, the
    same path production uses (Blueprint 5.1).
    """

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
    yield


def _push_body() -> bytes:
    """A GitHub push whose commit states a decision about MongoDB."""

    payload = {
        "ref": "refs/heads/main",
        "repository": {"full_name": "acme/payments"},
        "commits": [
            {
                "id": _SHA,
                "message": "We decided to move the payments service to MongoDB.",
                "author": {"username": "ps2024"},
            }
        ],
    }
    return json.dumps(payload).encode()


def _github_headers(body: bytes) -> dict[str, str]:
    key = get_settings().github_webhook_secret.encode()
    return {
        "X-Hub-Signature-256": "sha256="
        + hmac.new(key, body, hashlib.sha256).hexdigest(),
        "X-GitHub-Event": "push",
        "X-GitHub-Delivery": "step0-delivery",
        "Content-Type": "application/json",
    }


async def _auth_headers() -> dict[str, str]:
    pair = await issue_token_pair("user-1", "default", "a@b.com")
    return {"Authorization": f"Bearer {pair.access_token}"}


async def _source_exists() -> bool:
    driver = neo4j.get_driver()
    async with driver.session() as session:
        record = await (
            await session.run(
                "MATCH (s:Source {external_id: $eid}) RETURN s.external_id",
                eid=_EXTERNAL_ID,
            )
        ).single()
    return record is not None


async def _concept_linked() -> bool:
    driver = neo4j.get_driver()
    async with driver.session() as session:
        record = await (
            await session.run(
                "MATCH (c:Concept {name: $name})-[:MENTIONED_IN]->"
                "(s:Source {external_id: $eid}) RETURN c.name",
                name=_CONCEPT,
                eid=_EXTERNAL_ID,
            )
        ).single()
    return record is not None


def _cited_text(answer: str, citations: list[dict[str, Any]]) -> str:
    """Everything the answer cites, as one string for a substring check."""

    parts = [answer]
    for citation in citations:
        parts.append(str(citation.get("source_id", "")))
        parts.append(str(citation.get("excerpt", "")))
    return " ".join(parts)


async def test_webhook_to_query_cites_the_ingested_event() -> None:
    """POST webhook -> consumer -> POST /query -> answer cites the event."""

    body = _push_body()

    # 1. Signed GitHub webhook is accepted.
    async with api_client() as client:
        accepted = await client.post(
            GITHUB_URL, content=body, headers=_github_headers(body)
        )
    assert accepted.status_code == 202

    # 2. The consumer processes it and writes the graph.
    assert await StreamConsumer(retry_idle_ms=0, block_ms=50).run_once() == 1
    assert await _source_exists(), "the ingested Source must exist in Neo4j"
    assert await _concept_linked(), "a MongoDB Concept must exist, linked to the Source"

    # 3. Ask a question about the ingested event.
    headers = await _auth_headers()
    async with api_client() as client:
        response = await client.post(
            QUERY_URL,
            json={"question": "Why did we move the payments service to MongoDB?"},
            headers=headers,
        )

    assert response.status_code == 200
    data = response.json()["data"]
    answer = str(data.get("answer", ""))
    citations = list(data.get("citations", []))

    # 4. The answer must cite the concept that came from the event.
    #    This is the Step 0 contract: a non-empty answer is not enough.
    assert answer, "the answer must not be empty"
    assert citations, "the answer must carry at least one citation"
    cited = _cited_text(answer, citations)
    assert _CONCEPT in cited, (
        "the answer must cite the ingested concept "
        f"{_CONCEPT!r}; got answer={answer!r} citations={citations!r}"
    )
