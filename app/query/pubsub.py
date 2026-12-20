"""Redis pub/sub agent status events."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from app.shared.constants import AGENT_STATUS_CHANNEL
from app.shared.logger import get_logger
from app.shared.redis_metrics import record_redis_command

logger = get_logger(__name__)


async def _publish_agent_status(result: dict[str, Any], question: str) -> None:
    """Publish an agent_status event to AGENT_STATUS_CHANNEL.

    Skipped with a warning when Redis is unreachable: the query still
    succeeds, and the stream simply sees no progress events.
    """

    event = {
        "event": "agent_status",
        "query": question,
        "query_type": result.get("query_type", "FACTUAL"),
        "agents_used": list(result.get("agents_used", [])),
        "confidence": result.get("confidence", 0.0),
        "answer": result.get("answer"),
        "timestamp": datetime.now(UTC).isoformat(),
    }
    try:
        from app.database.redis import get_client

        record_redis_command("publish")
        await get_client().publish(AGENT_STATUS_CHANNEL, json.dumps(event))
    except Exception:
        logger.warning("agent_status.publish_skipped", exc_info=True)
