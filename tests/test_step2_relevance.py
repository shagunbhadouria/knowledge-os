"""Integration tests for Step 2: relevance cutoff and abstention.

Requires real Neo4j/MongoDB/Redis.
Run with: pytest -m integration tests/test_step2_relevance.py
"""

from __future__ import annotations

import pytest
from app.query.service import process_query
from app.retrieval.vector import vector_search_with_fallback
from app.shared.constants import ZERO_EVIDENCE_MESSAGE


@pytest.mark.integration
async def test_floor_filters_irrelevant_vector_results() -> None:
    """The relevance floor drops low-similarity vector results."""
    from app.database.schema import apply_schema
    from app.database.seeds.run import run_seed

    await apply_schema()
    await run_seed()

    results = await vector_search_with_fallback("What are the verified documents?")
    assert results == [], results


@pytest.mark.integration
async def test_known_answerable_query_still_retrieves() -> None:
    """A known answerable query must still retrieve and answer."""
    from app.database.schema import apply_schema
    from app.database.seeds.run import run_seed

    await apply_schema()
    await run_seed()

    result = await process_query("What auth method replaced session cookies?")
    assert result["answer"] != ZERO_EVIDENCE_MESSAGE
    assert result["citations"]


@pytest.mark.integration
async def test_system_meta_question_routes_to_stats() -> None:
    """System-meta questions are answered from stat queries, not retrieval."""
    from app.database.schema import apply_schema
    from app.database.seeds.run import run_seed

    await apply_schema()
    await run_seed()

    result = await process_query("how many sources")
    assert "sources" in result["answer"].lower()
    assert result["citations"] == []
    assert result["query_type"] == "META"
