"""Integration tests for Step 3: multi-node claims survive the guard.

Requires real Neo4j/MongoDB/Redis.
Run with: pytest -m integration tests/test_step3_multinode.py
"""

from __future__ import annotations

import pytest
from app.shared.constants import ZERO_EVIDENCE_MESSAGE


@pytest.mark.integration
async def test_multi_node_claim_kept() -> None:
    """The 'Who contributed to JWT auth?' case keeps its supported claim."""

    from app.database.schema import apply_schema
    from app.database.seeds.run import run_seed
    from app.query.service import process_query

    await apply_schema()
    await run_seed()

    result = await process_query("Who contributed to JWT auth?")
    assert result["answer"] != ZERO_EVIDENCE_MESSAGE
    assert result["answer_mode"] == "graph"


@pytest.mark.integration
async def test_relationship_items_carry_multi_node_text() -> None:
    """Graph expansion serialises relationship paths as evidence items."""

    from app.database.schema import apply_schema
    from app.database.seeds.run import run_seed
    from app.retrieval.graph_expansion import expand_from_items
    from app.retrieval.results import make_item

    await apply_schema()
    await run_seed()

    seed = make_item(
        node_id="concept:JWT auth",
        node_type="Concept",
        text="JWT auth",
        score=1.0,
        origin="bm25",
    )
    items = await expand_from_items([seed], hops=2, max_results=50)
    rels = [item for item in items if item["node_type"] == "Relationship"]
    assert rels, items
    assert any("Arjun" in item["text"] and "JWT" in item["text"] for item in rels)
