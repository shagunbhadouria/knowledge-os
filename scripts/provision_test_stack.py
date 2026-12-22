"""Provision Neo4j schema, Redis streams and (best effort) vector index.

Used by `make test-integration` on the isolated compose project. On local
mongo:7 the Atlas vector index command is unavailable; that failure is
expected and skipped, matching the CI integration job.
"""

from __future__ import annotations

import asyncio

from app.database.mongodb import ensure_vector_search_index
from app.database.redis import ensure_streams
from app.database.schema import apply_schema
from pymongo.errors import OperationFailure


async def main() -> None:
    await apply_schema()
    await ensure_streams()
    try:
        await ensure_vector_search_index()
    except OperationFailure as exc:
        print(f"Skipping vector search index: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
