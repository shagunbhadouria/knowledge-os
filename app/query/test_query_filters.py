"""Tests for POST /query filters (Blueprint 2.4) — Phase 2.

Covers two failures: the route accepted `body.filters` and dropped it,
and retrieve_and_fuse had no parameter to receive filters at all.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.auth.jwt_service import TokenPair, issue_token_pair
from app.query import routes
from app.retrieval import retrieve_and_fuse
from app.testing_support import api_client


@pytest.fixture
async def _auth_headers(_fake_redis: None) -> dict[str, str]:
    pair: TokenPair = await issue_token_pair("user-1", "default", "a@b.com")
    return {"Authorization": f"Bearer {pair.access_token}"}


def _node(node_id: str, *, valid_from: datetime, source_type: str) -> dict[str, Any]:
    return {
        "id": node_id,
        "name": node_id,
        "valid_from": valid_from,
        "source_type": source_type,
    }


async def test_query_route_passes_body_filters_to_the_service(
    _auth_headers: dict[str, str],
) -> None:
    filters = {"date_from": "2025-01-01", "source_type": "github"}
    with patch.object(
        routes,
        "process_query",
        new=AsyncMock(return_value={"query_type": "FACTUAL", "fused_results": []}),
    ) as process:
        async with api_client() as client:
            response = await client.post(
                "/api/v1/query",
                json={"question": "what is PostgreSQL", "filters": filters},
                headers=_auth_headers,
            )

    call = process.await_args
    assert call is not None
    assert response.status_code == 200
    assert call.kwargs["filters"] == filters


async def test_query_route_sends_no_filters_when_the_body_omits_them(
    _auth_headers: dict[str, str],
) -> None:
    with patch.object(
        routes,
        "process_query",
        new=AsyncMock(return_value={"query_type": "FACTUAL", "fused_results": []}),
    ) as process:
        async with api_client() as client:
            await client.post(
                "/api/v1/query",
                json={"question": "what is PostgreSQL"},
                headers=_auth_headers,
            )

    call = process.await_args
    assert call is not None
    assert call.kwargs["filters"] is None


async def test_retrieve_and_fuse_applies_date_and_source_filters() -> None:
    now = datetime.now(UTC)
    inside = _node("Sqlite", valid_from=now - timedelta(days=10), source_type="github")
    too_old = _node(
        "Oracle", valid_from=now - timedelta(days=400), source_type="github"
    )
    wrong_source = _node(
        "Kafka", valid_from=now - timedelta(days=5), source_type="slack"
    )

    with (
        patch(
            "app.retrieval.bm25_search",
            new=AsyncMock(return_value=[inside, too_old, wrong_source]),
        ),
        patch("app.retrieval.vector_search", new=AsyncMock(return_value=[])),
    ):
        result = await retrieve_and_fuse(
            "what databases do we use",
            filters={
                "date_from": (now - timedelta(days=30)).isoformat(),
                "source_type": "github",
            },
        )

    assert result["filters_applied"] is True
    assert [item["id"] for item in result["fused_results"]] == ["Sqlite"]


async def test_retrieve_and_fuse_without_filters_keeps_every_result() -> None:
    now = datetime.now(UTC)
    old = _node("Oracle", valid_from=now - timedelta(days=400), source_type="github")
    other = _node("Kafka", valid_from=now - timedelta(days=5), source_type="slack")

    with (
        patch("app.retrieval.bm25_search", new=AsyncMock(return_value=[old, other])),
        patch("app.retrieval.vector_search", new=AsyncMock(return_value=[])),
    ):
        result = await retrieve_and_fuse("what databases do we use")

    assert result["filters_applied"] is False
    assert {item["id"] for item in result["fused_results"]} == {"Oracle", "Kafka"}
