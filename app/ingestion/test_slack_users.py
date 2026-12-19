"""Tests for mapping Slack user ids to display names (A2)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest

from app.ingestion.handlers import handle_slack_callback
from app.ingestion.slack_users import resolve_slack_author
from app.ingestion.testing_support import FakeRawEventsCollection, slack_headers
from app.testing_support import api_client


def _users_info_client(
    payload: dict[str, Any], seen: list[httpx2.Request] | None = None
) -> httpx2.AsyncClient:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append(request)
        return httpx2.Response(200, json=payload)

    return httpx2.AsyncClient(transport=httpx2.MockTransport(handler))


class TestResolveSlackAuthor:
    async def test_token_calls_users_info_and_returns_display_name(self) -> None:
        seen: list[httpx2.Request] = []
        client = _users_info_client(
            {
                "ok": True,
                "user": {
                    "id": "U0PRIYA",
                    "real_name": "Priya Sharma",
                    "profile": {"display_name": "Priya Sharma"},
                },
            },
            seen,
        )

        author = await resolve_slack_author("U0PRIYA", token="xoxb-test", client=client)
        await client.aclose()

        assert author == "Priya Sharma"
        assert str(seen[0].url) == "https://slack.com/api/users.info?user=U0PRIYA"
        assert seen[0].headers["Authorization"] == "Bearer xoxb-test"

    async def test_real_name_used_when_display_name_is_empty(self) -> None:
        client = _users_info_client(
            {
                "ok": True,
                "user": {
                    "id": "U0PRIYA",
                    "real_name": "Priya Sharma",
                    "profile": {"display_name": ""},
                },
            }
        )

        author = await resolve_slack_author("U0PRIYA", token="xoxb-test", client=client)
        await client.aclose()

        assert author == "Priya Sharma"

    async def test_failed_lookup_falls_back_to_user_map(self) -> None:
        client = _users_info_client({"ok": False, "error": "user_not_found"})

        author = await resolve_slack_author(
            "U0PRIYA",
            token="xoxb-test",
            user_map=json.dumps({"U0PRIYA": "Priya Sharma"}),
            client=client,
        )
        await client.aclose()

        assert author == "Priya Sharma"

    async def test_http_error_falls_back_to_user_id(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ConnectError("slack down", request=request)

        client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))

        author = await resolve_slack_author("U0PRIYA", token="xoxb-test", client=client)
        await client.aclose()

        assert author == "U0PRIYA"

    async def test_user_map_used_without_token(self) -> None:
        author = await resolve_slack_author(
            "U0PRIYA",
            token=None,
            user_map=json.dumps({"U0PRIYA": "Priya Sharma"}),
        )

        assert author == "Priya Sharma"

    async def test_no_token_and_no_map_keeps_raw_id(self) -> None:
        assert await resolve_slack_author("U0PRIYA", token=None, user_map="") == (
            "U0PRIYA"
        )

    async def test_malformed_map_keeps_raw_id(self) -> None:
        assert (
            await resolve_slack_author("U0PRIYA", token=None, user_map="{not json")
            == "U0PRIYA"
        )


class TestSlackWebhookMapping:
    async def test_webhook_stores_mapped_display_name_as_author(
        self,
        _fake_redis: None,
        _raw_events: FakeRawEventsCollection,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "app.ingestion.handlers.get_settings",
            lambda: SimpleNamespace(
                slack_bot_token=None,
                slack_user_map=json.dumps({"U0PRIYA": "Priya Sharma"}),
            ),
        )
        body = json.dumps(
            {
                "type": "event_callback",
                "event_id": "Ev9",
                "event": {
                    "type": "message",
                    "user": "U0PRIYA",
                    "text": "we decided to use JWT",
                    "ts": "1700000000.000200",
                    "channel": "C1",
                },
            }
        ).encode()

        async with api_client() as client:
            response = await client.post(
                "/api/v1/ingest/slack/webhook",
                content=body,
                headers=slack_headers(body),
            )

        assert response.status_code == 202
        (doc,) = _raw_events.docs
        assert doc["normalized_event"]["author"] == "Priya Sharma"

    async def test_handler_without_mapping_keeps_raw_user_id(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.ingestion.handlers.get_settings",
            lambda: SimpleNamespace(slack_bot_token=None, slack_user_map=""),
        )
        payload = {
            "type": "event_callback",
            "event_id": "Ev1",
            "event": {
                "type": "message",
                "user": "U0PRIYA",
                "text": "hello",
                "ts": "1700000000.000300",
                "channel": "C1",
            },
        }
        captured = []

        async def ingest_events(events: list[Any], *_args: Any, **_kwargs: Any) -> Any:
            captured.extend(events)
            return SimpleNamespace(event_id="Ev1", queued=True)

        monkeypatch.setattr("app.ingestion.handlers.ingest_events", ingest_events)

        await handle_slack_callback(payload)

        assert captured[0].author == "U0PRIYA"
