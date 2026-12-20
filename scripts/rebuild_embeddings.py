"""Re-embed every document in the MongoDB embeddings collection (DEP-2 / R-101).

Run after changing the embedding runtime or model. The script re-computes
each row from its stored content_text, updates the vector in place, and
records the locked model name plus the runtime version.

Usage:
    python scripts/rebuild_embeddings.py
    python scripts/rebuild_embeddings.py --dry-run --batch-size 32
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import mongodb
from app.entity_resolution.stage2_semantic import embed_many, get_embedding_model
from app.shared.constants import (
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL_NAME,
    EMBEDDING_MODEL_VERSION,
)


def _embedding_text(document: dict[str, Any]) -> str:
    text = document.get("content_text")
    return text if isinstance(text, str) and text.strip() else ""


async def reembed_embeddings(
    *, batch_size: int = 64, dry_run: bool = False
) -> dict[str, int]:
    """Re-embed all documents with content_text; return counts."""

    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    collection = mongodb.get_embeddings_collection()
    documents = [document async for document in collection.find({})]
    valid = [
        (document, _embedding_text(document))
        for document in documents
        if _embedding_text(document)
    ]
    skipped = len(documents) - len(valid)
    get_embedding_model()
    updated = 0
    for start in range(0, len(valid), batch_size):
        batch = valid[start : start + batch_size]
        vectors = embed_many([text for _, text in batch])
        for (document, _text), vector in zip(batch, vectors, strict=True):
            if len(vector) != EMBEDDING_DIMENSIONS:
                raise RuntimeError(
                    f"unexpected embedding length for {document.get('neo4j_node_id')}: "
                    f"{len(vector)}"
                )
            updated += 1
            if dry_run:
                continue
            await collection.update_one(
                {"_id": document["_id"]},
                {
                    "$set": {
                        "embedding": vector,
                        "embedding_model": EMBEDDING_MODEL_NAME,
                        "embedding_model_version": EMBEDDING_MODEL_VERSION,
                        "embedded_at": datetime.now(UTC),
                    }
                },
            )
    return {
        "total": len(documents),
        "updated": updated,
        "skipped": skipped,
        "dry_run": int(dry_run),
    }


async def _main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--batch-size", type=int, default=64)
    args = parser.parse_args()
    try:
        summary = await reembed_embeddings(
            batch_size=args.batch_size, dry_run=args.dry_run
        )
        print(json.dumps(summary, sort_keys=True))
    finally:
        await mongodb.close_client()


if __name__ == "__main__":
    asyncio.run(_main())
