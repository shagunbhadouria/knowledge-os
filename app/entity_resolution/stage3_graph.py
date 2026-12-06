"""Stage 3 of entity resolution: Neo4j graph-neighborhood evidence.

Blueprint 2.2's worked example is the specification:
"ps2024 on GitHub and Priya Sharma on Slack share 7 common graph
neighbors" — two identities whose *strings* share nothing can still be the
same person when they authored the same sources or are credited with
expertise in the same concepts.

Two callers, two shapes of the same idea:

- `shared_neighbor_score(count)` — the Blueprint's literal case, used when
  both identities already exist as Entity nodes (the merge-review path and
  `resolve_pair`). The count itself comes from
  `app.entity_resolution.repository.get_shared_neighbor_count`, which is
  Cypher and therefore lives in the repository layer.
- `concept_overlap_score(event_concepts, entity_concepts)` — the case that
  actually occurs at ingestion time. When a brand-new handle arrives, the
  *other* entity does not exist yet, so there are no two nodes to share
  neighbors. What is known is which concepts this event talks about and
  which concepts each candidate is already crediting with expertise; the
  overlap is the same signal one hop earlier.

Scoring is deliberately capped at 1.0 and is never sufficient on its own:
the resolver applies it as a bounded boost (ENTITY_RESOLUTION_GRAPH_BOOST_MAX)
and only to token-compatible name pairs, because "works on the same team"
is exactly the evidence that must not merge two different colleagues.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.shared.constants import STAGE3_SHARED_NEIGHBOR_SATURATION


def shared_neighbor_score(shared_neighbors: int) -> float:
    """Map a shared-neighbor count to [0, 1] with 7 as saturation.

    Saturating rather than linear-unbounded because a tenth shared source
    is not meaningfully stronger evidence than a seventh, and an unbounded
    score would let one very active pair dominate every threshold test.
    Negative input is a caller bug, treated as zero rather than raising:
    `count()` in Cypher cannot return negative, so a negative can only come
    from a mocked test double.
    """

    if shared_neighbors <= 0:
        return 0.0
    return min(1.0, shared_neighbors / STAGE3_SHARED_NEIGHBOR_SATURATION)


def _normalize_concepts(concepts: Iterable[str]) -> set[str]:
    return {concept.strip().lower() for concept in concepts if concept.strip()}


def concept_overlap_score(
    event_concepts: Iterable[str], entity_concepts: Iterable[str]
) -> float:
    """Fraction of the event's concepts this entity already has expertise in.

    Asymmetric on purpose: the question is "how much of what this event is
    about does this candidate already know", not "how similar are their
    topic sets". An entity with a huge expertise list should not score high
    just for being broad.
    """

    wanted = _normalize_concepts(event_concepts)
    known = _normalize_concepts(entity_concepts)
    if not wanted or not known:
        return 0.0
    return len(wanted & known) / len(wanted)
