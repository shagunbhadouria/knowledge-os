"""Synthesis Specialist for COMPLEX queries (fallback — not a 4th specialist).

Handles COMPLEX queries ("how does X compare to Y?", "evaluate the trade-offs").
Since a 4th specialist is rejected as scope creep, this specialist serves
as a fallback within the existing SpecialistRouting logic. It produces a
deterministic extractive answer from the retrieved context, without any
LLM calls.

Blueprint 8.1: COMPLEX is the catch-all for comparative/evaluative language.
"""

from __future__ import annotations

from typing import Any

#: Template for when no answer parts are available.
_NO_ANSWER_TEMPLATE = "No comparative analysis available."


# ---------------------------------------------------------------------------
# Specialist runner entry point
# ---------------------------------------------------------------------------


def run(state: dict[str, Any], /) -> dict[str, Any]:
    """Entry point for the SynthesisSpecialist.

    For COMPLEX queries ("how does X compare to Y?", "evaluate the trade-offs"):
      1. Use retrieved_context to produce a deterministic extractive answer
      2. Cite the supporting nodes
      3. Compute a simple confidence score
    """
    state = dict(state)
    qt = state.get("query_type", "")
    ctx = state.get("retrieved_context", [])

    if qt != "COMPLEX":
        return {
            "specialist": "SynthesisSpecialist",
            "mode": "not_complex",
            "results": [],
        }

    # Deterministic extractive answer from context
    answer_parts: list[str] = []
    citations: list[str] = []

    for node in ctx:
        text = node.get("text", "")
        nid = node.get("id", "")
        if text:
            answer_parts.append(text)
            citations.append(nid)

    # Build the answer string
    if answer_parts:
        answer = " ".join(answer_parts)
    else:
        answer = _NO_ANSWER_TEMPLATE

    # Compute a simple confidence based on citation coverage
    distinct_sources = len(set(citations)) if citations else 0
    confidence = min(1.0, 0.4 + 0.2 * distinct_sources) if distinct_sources else 0.0

    output = {
        "specialist": "SynthesisSpecialist",
        "mode": "complex_extractive",
        "answer": answer,
        "citations": citations,
        "confidence": confidence,
    }

    return output
