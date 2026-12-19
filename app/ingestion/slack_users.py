"""Map Slack user ids to display names (A2).

Slack events carry only a user id (for example ``U0PRIYA``). Resolution
must see a display name, so this module maps the id with two optional
sources:

1. ``SLACK_BOT_TOKEN``: one Slack ``users.info`` call per lookup.
2. ``SLACK_USER_MAP``: a JSON object of ``user_id -> display name``.

Neither source is required. A missing or failing source never blocks
ingestion: the raw user id is returned unchanged and the failure is logged.
"""

from __future__ import annotations

import json

import httpx2

from app.shared.constants import (
    SLACK_USERS_INFO_URL,
    SLACK_USERS_TIMEOUT_SECONDS,
)
from app.shared.logger import get_logger

logger = get_logger(__name__)


def parse_slack_user_map(raw: str) -> dict[str, str]:
    """Parse the JSON user map setting.

    A malformed value is logged as an error and treated as empty, because
    ingestion must keep moving when this optional setting is wrong.
    """

    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        logger.error("slack.user_map_invalid_json")
        return {}
    if not isinstance(parsed, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in parsed.items()
    ):
        logger.error("slack.user_map_invalid_shape")
        return {}
    return {key: value.strip() for key, value in parsed.items() if value.strip()}


async def lookup_slack_display_name(
    user_id: str,
    *,
    token: str,
    client: httpx2.AsyncClient | None = None,
) -> str | None:
    """Return the Slack display name for a user id, or None if unavailable."""

    http = client or httpx2.AsyncClient(timeout=SLACK_USERS_TIMEOUT_SECONDS)
    owns_client = client is None
    try:
        response = await http.get(
            SLACK_USERS_INFO_URL,
            params={"user": user_id},
            headers={"Authorization": f"Bearer {token}"},
        )
        response.raise_for_status()
        body = response.json()
    except (httpx2.HTTPError, ValueError) as exc:
        logger.warning(
            "slack.users_info_failed", user_id=user_id, error=type(exc).__name__
        )
        return None
    finally:
        if owns_client:
            await http.aclose()

    if not isinstance(body, dict) or not body.get("ok"):
        error = body.get("error") if isinstance(body, dict) else "malformed"
        logger.warning("slack.users_info_rejected", user_id=user_id, error=str(error))
        return None

    user = body.get("user") or {}
    profile = user.get("profile") or {}
    name = str(profile.get("display_name") or user.get("real_name") or "").strip()
    return name or None


async def resolve_slack_author(
    user_id: str,
    *,
    token: str | None = None,
    user_map: str = "",
    client: httpx2.AsyncClient | None = None,
) -> str:
    """Map a Slack user id to a display name, or return the id unchanged."""

    if token:
        name = await lookup_slack_display_name(user_id, token=token, client=client)
        if name:
            return name
    mapped = parse_slack_user_map(user_map).get(user_id)
    if mapped:
        return mapped
    if token or user_map.strip():
        logger.info("slack.author_unmapped", user_id=user_id)
    return user_id
