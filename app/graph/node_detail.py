"""Derived fields for GET /graph/node/{id} (Blueprint 2.4).

Pure helpers only (Rule R-54): no Neo4j, no LLM. The route feeds them
real graph facts from app.graph.repository, and they decide the
`verified` flag and the recency window the ConfidenceScorer needs.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

#: Node properties that mean a human checked the node. Blueprint 2.3
#: gives generated documents trust_tier "community_verified"; graph
#: nodes written by app/graph/writer.py carry no verified flag at all,
#: so this is False unless one of these is present.
_VERIFIED_TIERS = frozenset({"approved", "community_verified", "verified"})


def is_verified(properties: dict[str, Any]) -> bool:
    """True when the node's own properties say it was verified."""

    if properties.get("verified") is True:
        return True
    return str(properties.get("trust_tier", "")) in _VERIFIED_TIERS


def recency_days(ingested_at: datetime | None, *, now: datetime) -> int | None:
    """Whole days between *ingested_at* and *now*.

    None means "no source dated this node", which the scorer treats as
    no recency penalty. A future timestamp (clock skew) yields 0, never
    a negative age.
    """

    if ingested_at is None:
        return None
    if ingested_at.tzinfo is None:
        ingested_at = ingested_at.replace(tzinfo=UTC)
    return max(0, (now - ingested_at).days)
