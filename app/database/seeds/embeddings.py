"""Write seed embeddings into MongoDB, only when missing (idempotent)."""

from __future__ import annotations

from typing import Literal

from app.database.mongo_repository import (
    find_embedding_by_neo4j_node_id,
    insert_embedding,
)
from app.database.seeds.data import CONCEPTS, DECISIONS, SOURCES
from app.entity_resolution.stage2_semantic import get_embedding_model
from app.shared.node_ids import decision_uid_for_statement


async def _insert_if_missing(
    *,
    raw_event_id: str,
    neo4j_node_id: str,
    node_type: Literal["Concept", "Decision", "Source", "Entity"],
    content_text: str,
    embedding: list[float],
) -> None:
    if await find_embedding_by_neo4j_node_id(neo4j_node_id):
        return
    await insert_embedding(
        raw_event_id=raw_event_id,
        neo4j_node_id=neo4j_node_id,
        node_type=node_type,
        content_text=content_text,
        embedding=embedding,
    )


async def _write_concept_embeddings() -> None:
    for concept in CONCEPTS:
        cn = concept["name"]
        vector = get_embedding_model().encode(cn, normalize_embeddings=True).tolist()
        await _insert_if_missing(
            raw_event_id=concept.get("external_id", "seed"),
            neo4j_node_id=f"concept:{cn}",
            node_type="Concept",
            content_text=cn,
            embedding=vector,
        )


async def _write_decision_embeddings() -> None:
    for decision in DECISIONS:
        uid = decision_uid_for_statement(decision["statement"])
        vector = (
            get_embedding_model()
            .encode(decision["statement"], normalize_embeddings=True)
            .tolist()
        )
        await _insert_if_missing(
            raw_event_id="seed",
            neo4j_node_id=f"decision:{uid}",
            node_type="Decision",
            content_text=decision["statement"],
            embedding=vector,
        )


async def _write_source_embeddings() -> None:
    for source in SOURCES:
        vector = (
            get_embedding_model()
            .encode(source["content_preview"], normalize_embeddings=True)
            .tolist()
        )
        await _insert_if_missing(
            raw_event_id=source["external_id"],
            neo4j_node_id=f"source:{source['external_id']}",
            node_type="Source",
            content_text=source["content_preview"],
            embedding=vector,
        )


async def write_seed_embeddings() -> None:
    """Insert seed embeddings that do not exist yet (DEBT-008)."""

    await _write_concept_embeddings()
    await _write_decision_embeddings()
    await _write_source_embeddings()


__all__ = ["write_seed_embeddings"]
