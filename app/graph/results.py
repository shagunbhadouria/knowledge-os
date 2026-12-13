"""Result shape for one graph write."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.graph.classifier import Classification
from app.graph.contradiction_detector import ContradictionFinding


@dataclass(frozen=True)
class GraphWriteResult:
    """What one event changed. `source_created` False means it was a replay."""

    external_id: str
    source_created: bool
    entity_canonical_name: str
    concept_names: list[str] = field(default_factory=list)
    decision_id: str | None = None
    reversed_decision_ids: list[str] = field(default_factory=list)
    question_id: str | None = None
    classification: Classification | None = None
    contradictions: list[ContradictionFinding] = field(default_factory=list)


def neo4j_node_ids(result: GraphWriteResult) -> list[str]:
    """Node identifiers one write created, for raw_events.neo4j_node_ids."""

    ids = [f"source:{result.external_id}"]
    ids += [f"concept:{name}" for name in result.concept_names]
    if result.entity_canonical_name:
        ids.append(f"entity:{result.entity_canonical_name}")
    if result.decision_id:
        ids.append(f"decision:{result.decision_id}")
    if result.question_id:
        ids.append(f"question:{result.question_id}")
    return ids
