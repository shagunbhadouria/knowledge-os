"""Rebuild embeddings stored in MongoDB for every Concept node.

Usage:
    python scripts/rebuild_embeddings.py
"""

from __future__ import annotations

import asyncio

from app.database.mongo_repository import find_embedding_by_neo4j_node_id
from app.database.mongodb import get_database
from app.database.neo4j import get_driver
from app.entity_resolution.stage2_semantic import embed_text, get_embedding_model
from app.shared.constants import EMBEDDING_DIMENSIONS


async def main() -> None:
    driver = get_driver()
    async with driver.session() as session:
        result = await session.run("MATCH (c:Concept) RETURN c.name AS name")
        concepts = [record["name"] for record in await result.data()]

    # Ensure model loads once.
    get_embedding_model()

    collection = get_database()["embeddings"]
    for name in concepts:
        node_id = f"concept:{name}"
        vector = embed_text(name)
        if len(vector) != EMBEDDING_DIMENSIONS:
            raise RuntimeError(f"unexpected embedding length for {name}: {len(vector)}")
        existing = await find_embedding_by_neo4j_node_id(node_id)
        if existing:
            await collection.delete_one({"_id": existing["_id"]})
        await collection.insert_one(
            {
                "raw_event_id": "rebuild",
                "neo4j_node_id": node_id,
                "node_type": "Concept",
                "content_text": name,
                "embedding": vector,
                "embedding_model": "all-MiniLM-L6-v2",
            }
        )
        print(f"rebuilt embedding for {name}")


if __name__ == "__main__":
    asyncio.run(main())
