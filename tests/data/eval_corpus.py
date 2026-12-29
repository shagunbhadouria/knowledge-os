"""Committed eval corpus fixture loaded through the real ingestion path.

The seed dataset provides the seeded concepts, decisions and sources that
the eval queries expect (including ``decision:34f525...``,
``decision:7f58f8...`` and ``source:seed-pr-203``). The events below add the
ingested answers with fixed ``external_id`` values, so reloading them is
idempotent and their Decision uid values match ``tests/data/eval_queries.py``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass(frozen=True)
class CorpusEvent:
    """One fixed event to ingest for the eval corpus."""

    source_type: str
    external_id: str
    event_type: str
    content: str
    author: str
    occurred_at: datetime
    url: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


EVENTS: list[CorpusEvent] = [
    CorpusEvent(
        source_type="file",
        external_id=(
            "file:c0bfb616a12986db4a678a74be52a32588681e5327272d953b023dbafaf2ec50:0"
        ),
        event_type="file_chunk",
        content="We chose NATS for the billing queue because Kafka was too heavy.",
        author="Priya Sharma",
        occurred_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        metadata={
            "concepts": ["NATS", "Kafka", "billing queue", "messaging system"],
        },
    ),
    CorpusEvent(
        source_type="github",
        external_id=(
            "github:commit:acme/webapp:" "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
        ),
        event_type="push",
        content=(
            "We decided to switch auth from server sessions to JWT because "
            "cookies kept breaking on mobile."
        ),
        author="Arjun Mehta",
        occurred_at=datetime(2026, 12, 1, 11, 0, tzinfo=UTC),
        url="https://github.com/shagunbhadouria/knowledge-os/commit/a1b2c3d4",
        metadata={"concepts": ["JWT"]},
    ),
    CorpusEvent(
        source_type="slack",
        external_id="slack:message:C04BILLING:1797574992.000100",
        event_type="message",
        content=(
            "We decided to move billing alerts from email to Slack notifications "
            "because finance kept missing the emails."
        ),
        author="Priya Sharma",
        occurred_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        metadata={
            "concepts": [
                "billing alerts",
                "email notifications",
                "Slack notifications",
                "finance team",
            ],
        },
    ),
    CorpusEvent(
        source_type="file",
        external_id="file:eval-redis-caching:0",
        event_type="file_chunk",
        content="The deployment pipeline uses Redis for caching.",
        author="Divya Rao",
        occurred_at=datetime(2026, 12, 1, 13, 0, tzinfo=UTC),
        metadata={"concepts": ["Redis", "deployment pipeline", "caching"]},
    ),
]


__all__ = ["CorpusEvent", "EVENTS"]
