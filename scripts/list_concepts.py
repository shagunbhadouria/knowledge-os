"""List Concept nodes with their source count.

Use this to spot junk concepts. A concept with a high source count comes
from many sources and is a good target for cleanup.

Usage:
    .venv/bin/python scripts/list_concepts.py
    .venv/bin/python scripts/list_concepts.py --limit 500

If `.env` points NEO4J_URI at the docker service name (`neo4j`), run from
the host with the published port instead:
    NEO4J_URI=bolt://localhost:7687 .venv/bin/python scripts/list_concepts.py

`source_count` is the number of distinct Sources linked to the concept by
MENTIONED_IN. `stored` is the Concept.source_count value kept on the node.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database.neo4j import close_driver, get_driver  # noqa: E402

_QUERY = """
MATCH (c:Concept)
OPTIONAL MATCH (c)-[:MENTIONED_IN]->(s:Source)
WITH c, count(DISTINCT s) AS source_count
RETURN coalesce(c.name, '') AS name,
       coalesce(c.source_count, 0) AS stored,
       source_count
ORDER BY source_count DESC, name ASC
LIMIT $limit
"""


async def list_concepts(limit: int) -> None:
    driver = get_driver()
    try:
        async with driver.session() as session:
            result = await session.run(_QUERY, limit=limit)
            rows = await result.data()
    finally:
        await close_driver()

    if not rows:
        print("No Concept nodes found.")
        return
    print(f"{'sources':>7}  {'stored':>6}  concept")
    for row in rows:
        print(f"{row['source_count']:>7}  {row['stored']:>6}  {row['name']}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="List Concept nodes with their source count."
    )
    parser.add_argument(
        "--limit", type=int, default=200, help="Maximum concepts to print."
    )
    args = parser.parse_args()
    asyncio.run(list_concepts(args.limit))


if __name__ == "__main__":
    main()
