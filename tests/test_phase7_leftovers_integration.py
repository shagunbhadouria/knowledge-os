"""Phase 7 leftovers: Decision uids and cross-label graph expansion.

Both gaps were logged as NOT DONE in CHANGELOG.md when Phase 7 closed:
  - seeded Decisions had no `uid`, so their retrieval id was the statement;
  - graph expansion only walked Concept -> Concept, never to a Decision.

Real Neo4j 4.4 required. Run with:
    pytest -m integration tests/test_phase7_leftovers_integration.py
"""

from __future__ import annotations

import pytest
from app.retrieval.bm25 import bm25_search
from app.retrieval.graph_expansion import expand_from_items, expand_graph
from app.retrieval.results import make_item


async def _seed() -> None:
    from app.database.schema import apply_schema
    from app.database.seeds.run import run_seed

    await apply_schema()
    await run_seed()


@pytest.mark.integration
async def test_seeded_decisions_carry_a_uid() -> None:
    """Every seeded Decision has a uid, so no lookup falls back to text."""

    from app.database.neo4j import get_driver

    await _seed()

    async with get_driver().session() as session:
        records = await (
            await session.run(
                "MATCH (d:Decision) RETURN d.uid AS uid, d.statement AS text"
            )
        ).data()

    assert records, "the seed must create Decisions"
    missing = [record["text"] for record in records if not record["uid"]]
    assert missing == [], f"Decisions without a uid: {missing}"
    assert len({record["uid"] for record in records}) == len(records)


@pytest.mark.integration
async def test_bm25_decision_id_is_the_uid_not_the_statement() -> None:
    """A Decision hit is identified by its uid, never by its statement text."""

    await _seed()

    results = await bm25_search("events service", top_k=10)
    hits = [item for item in results if item["node_type"] == "Decision"]

    assert hits, results
    hit = hits[0]
    uid = hit["properties"].get("uid")
    assert uid, f"seeded Decision has no uid: {sorted(hit['properties'])}"
    assert hit["id"] == f"decision:{uid}"
    assert hit["text"] not in hit["id"]


@pytest.mark.integration
async def test_expand_graph_reaches_a_decision_neighbour() -> None:
    """Expansion from a seeded Concept must reach its Decision, not only Concepts."""

    await _seed()

    neighbours = await expand_graph(["MongoDB"], hops=2, max_results=50)

    statements = [
        node["statement"]
        for node in neighbours
        if isinstance(node.get("statement"), str)
    ]
    assert statements, f"no Decision neighbours returned: {neighbours}"
    assert any("MongoDB" in statement for statement in statements)


@pytest.mark.integration
async def test_expand_from_items_returns_typed_decision_items() -> None:
    """Expansion returns the shared item shape for every node label."""

    await _seed()

    seed = make_item(
        node_id="concept:MongoDB",
        node_type="Concept",
        text="MongoDB",
        score=1.0,
        origin="bm25",
    )
    items = await expand_from_items([seed], hops=2, max_results=20)

    decisions = [item for item in items if item["node_type"] == "Decision"]
    assert decisions, items
    decision = decisions[0]
    assert decision["id"].startswith("decision:")
    assert decision["id"] != f"decision:{decision['text']}"
    assert decision["origin"] == "graph"
