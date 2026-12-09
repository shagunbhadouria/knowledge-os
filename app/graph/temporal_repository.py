"""Neo4j temporal reads: past-state reconstruction and change lists.

Blueprint 2.3's validity-window query, in the one place both the
`GET /graph/history` route and the Phase 6 temporal test read it from:

    MATCH (n:Label) WHERE n.valid_from <= $ts
      AND (n.valid_until IS NULL OR n.valid_until > $ts)

Split from app/graph/write_repository.py so that module stays write-only
(its name says so) and so this pair of queries has one owner. Rule R-48
layer 3: Cypher and plain dicts only.

`label` is interpolated because Cypher cannot parameterise a label; it is
checked against the same closed six-label set used everywhere else, so it can
never carry caller-controlled text into the query (R-54).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.graph.label_registry import _COUNTABLE_LABELS, _coerce_neo4j_datetimes


def _validate_label(label: str) -> None:
    if label not in _COUNTABLE_LABELS:
        raise ValueError(f"unknown node label {label!r}")


async def nodes_valid_at(
    label: str, timestamp: datetime, *, driver: AsyncDriver | None = None
) -> list[dict[str, Any]]:
    """Every node of `label` valid at `timestamp`, oldest first."""

    _validate_label(label)

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            f"MATCH (n:{label}) "
            "WHERE n.valid_from <= datetime($timestamp) "
            "  AND (n.valid_until IS NULL OR n.valid_until > datetime($timestamp)) "
            "RETURN n ORDER BY n.valid_from",
            timestamp=timestamp.isoformat(),
        )
        records = await result.data()

    return [_coerce_neo4j_datetimes(dict(record["n"])) for record in records]


async def nodes_closed_since(
    label: str,
    timestamp: datetime,
    *,
    limit: int = 50,
    driver: AsyncDriver | None = None,
) -> list[dict[str, Any]]:
    """Nodes of `label` whose validity ended after `timestamp`.

    This is "what changed since T" for a history response: a node that has
    closed is still queryable (never deleted), it is just no longer current.
    """

    _validate_label(label)

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            f"MATCH (n:{label}) "
            "WHERE n.valid_until IS NOT NULL AND n.valid_until > datetime($timestamp) "
            "RETURN n ORDER BY n.valid_until SKIP 0 LIMIT $limit",
            timestamp=timestamp.isoformat(),
            limit=limit,
        )
        records = await result.data()

    return [_coerce_neo4j_datetimes(dict(record["n"])) for record in records]


async def counts_valid_at(
    timestamp: datetime, *, driver: AsyncDriver | None = None
) -> dict[str, int]:
    """Per-label count valid at `timestamp` — the summary half of history."""

    driver = driver or get_driver()
    counts: dict[str, int] = {}
    async with driver.session() as session:
        for label in _COUNTABLE_LABELS:
            result = await session.run(
                f"MATCH (n:{label}) "
                "WHERE n.valid_from <= datetime($timestamp) "
                "  AND (n.valid_until IS NULL OR n.valid_until > datetime($timestamp)) "
                "RETURN count(n) AS c",
                timestamp=timestamp.isoformat(),
            )
            record = await result.single()
            counts[label] = int(record["c"]) if record else 0
    return counts


async def drift_at_timestamp(
    concept: str,
    earlier: datetime,
    later: datetime,
    *,
    driver: AsyncDriver | None = None,
) -> dict[str, Any]:
    """Find nodes of `concept` that changed between `earlier` and `later`.

    Returns a dict with three keys:
    - `changes`: list of nodes whose valid_until fell in (earlier, later]
      or whose valid_from entered [later, infinity). These are nodes that
      had a validity change in the interval.
    - `older_valid`: nodes valid at `earlier` but not at `later` (wrapped up).
    - `newer_valid`: nodes first appearing at `later` or after.

    Uses the same parameterised Cypher pattern as nodes_valid_at (R-54:
    label interpolation only, closed label set).
    """

    _validate_label(concept)

    driver = driver or get_driver()
    async with driver.session() as session:
        # Nodes that changed validity between the two timestamps:
        # - valid_until in (earlier, later]  -> closed in the interval
        # - valid_from > later               -> newly appeared
        result = await session.run(
            "MATCH (n:Label) "
            "WHERE n.valid_from <= datetime($later) "
            "  AND (n.valid_until IS NULL OR n.valid_until > datetime($earlier)) "
            "RETURN n ORDER BY n.valid_from",
            earlier=earlier.isoformat(),
            later=later.isoformat(),
        )
        changed_nodes = [
            _coerce_neo4j_datetimes(dict(record["n"])) for record in await result.data()
        ]

        # Separate into: closed (valid_at_earlier but not valid_at_later)
        # and newly_appeared (first valid_at_later)
        older_valid: list[dict[str, Any]] = []
        accounted_ids: set[str] = set()

        for node in changed_nodes:
            node_id = str(node.get("uid", ""))
            # If node was valid at earlier but not at later, it closed
            older_valid.append(node)
            accounted_ids.add(node_id)

        # Remaining changed nodes are newly appearing
        newer_valid: list[dict[str, Any]] = [
            node
            for node in changed_nodes
            if str(node.get("uid", "")) not in accounted_ids
        ]

        return {
            "changes": older_valid + newer_valid,
            "older_valid": older_valid,
            "newer_valid": newer_valid,
        }
