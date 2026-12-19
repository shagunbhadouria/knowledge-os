"""Slack user-id mapping keeps a display name in evidence."""

from __future__ import annotations

import json

from app.ingestion.slack_users import parse_slack_user_map, resolve_slack_author


def test_user_map_returns_display_name() -> None:
    mapping = json.dumps({"U0PRIYA": "Priya Sharma"})
    assert parse_slack_user_map(mapping) == {"U0PRIYA": "Priya Sharma"}


def test_malformed_map_is_empty() -> None:
    assert parse_slack_user_map("{not json") == {}


async def test_resolve_uses_map_without_a_bot_token() -> None:
    author = await resolve_slack_author(
        "U0PRIYA",
        token=None,
        user_map=json.dumps({"U0PRIYA": "Priya Sharma"}),
    )
    assert author == "Priya Sharma"


async def test_resolve_keeps_raw_id_when_no_mapping_exists() -> None:
    assert await resolve_slack_author("U0PRIYA", token=None, user_map="") == ("U0PRIYA")
