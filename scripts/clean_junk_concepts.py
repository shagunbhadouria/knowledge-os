"""List or delete junk Concept nodes (file formats, branch names, generic words).

Uses the same rule as concept extraction (`app.graph.concepts.is_junk_concept`).
Dry run by default. Add `--delete` to remove the listed Concept nodes and their
MongoDB embeddings.

Usage (from the host, with published ports):
    NEO4J_URI=bolt://localhost:7687 \\
    MONGODB_URI=mongodb://localhost:27017/omnirag?directConnection=true \\
    .venv/bin/python scripts/clean_junk_concepts.py
    ... --delete
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database.mongodb import close_client, get_database  # noqa: E402
from app.database.neo4j import close_driver, get_driver  # noqa: E402
from app.graph.concepts import is_junk_concept  # noqa: E402

_LIST_QUERY = """
MATCH (c:Concept)
OPTIONAL MATCH (c)-[:MENTIONED_IN]->(s:Source)
WITH c, count(DISTINCT s) AS sources
RETURN coalesce(c.name, '') AS name, sources
ORDER BY sources DESC, name ASC
"""

_DELETE_QUERY = """
MATCH (c:Concept)
WHERE c.name IN $names
DETACH DELETE c
"""


async def clean_junk_concepts(*, delete: bool) -> int:
    driver = get_driver()
    try:
        async with driver.session() as session:
            result = await session.run(_LIST_QUERY)
            rows = await result.data()
            junk = [row for row in rows if is_junk_concept(str(row["name"]))]

            if not junk:
                print("No junk concepts found.")
                return 0

            print(f"{'sources':>7}  concept")
            for row in junk:
                print(f"{row['sources']:>7}  {row['name']}")

            if not delete:
                print(
                    f"\nDry run: {len(junk)} junk concept(s). Add --delete to remove."
                )
                return len(junk)

            names = [str(row["name"]) for row in junk]
            await session.run(_DELETE_QUERY, names=names)
            embeddings = await get_database()["embeddings"].delete_many(
                {
                    "node_type": "Concept",
                    "neo4j_node_id": {"$in": [f"concept:{name}" for name in names]},
                }
            )
            print(
                f"\nDeleted {len(names)} concept(s) and "
                f"{embeddings.deleted_count} embedding(s)."
            )
            return len(names)
    finally:
        await close_driver()
        await close_client()


def main() -> None:
    parser = argparse.ArgumentParser(description="List or delete junk Concept nodes.")
    parser.add_argument(
        "--delete",
        action="store_true",
        help="Delete the listed concepts and their MongoDB embeddings.",
    )
    args = parser.parse_args()
    asyncio.run(clean_junk_concepts(delete=args.delete))


if __name__ == "__main__":
    main()
