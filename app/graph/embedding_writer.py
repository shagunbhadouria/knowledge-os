"""Node embeddings for the graph writer: Concept, Decision and Source.

Blueprint 2.3 stores one embeddings document per node. The writer used to
embed Concept names only, so retrieval never saw a Decision statement or a
Source's text and could not answer "why did we..." questions.

Split out of app/graph/writer.py to keep that file under the 300-line limit
(plan rule 6).
"""

from __future__ import annotations

from typing import Literal

from app.database.mongo_repository import (
    find_embedding_by_neo4j_node_id,
    insert_embedding,
)
from app.entity_resolution.stage2_semantic import embed_text
from app.shared.logger import get_logger

logger = get_logger(__name__)

NodeType = Literal["Concept", "Decision", "Source", "Entity"]


async def store_embedding(
    *,
    raw_event_id: str,
    node_id: str,
    node_type: NodeType,
    text: str,
) -> bool:
    """Embed one node's text and store the 384-d vector once.

    Returns True when a vector was inserted, False when this node already had
    one — a retried event must not write a second row for the same node.
    """

    if await find_embedding_by_neo4j_node_id(node_id):
        return False
    vector = embed_text(text)
    await insert_embedding(
        raw_event_id=raw_event_id,
        neo4j_node_id=node_id,
        node_type=node_type,
        content_text=text,
        embedding=vector,
    )
    return True
