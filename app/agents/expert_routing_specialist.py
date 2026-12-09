"""Expert Routing Specialist for EXPERTISE queries.

Routes EXPERTISE queries (who is the expert on Kubernetes? who published
on sharding?) to graph traversal logic to find entities with expertise
in the relevant concepts. Uses the find_expert tool to locate experts
and their expertise weights.
"""

from __future__ import annotations

from typing import Any

from app.agents.tools import find_expert

# ---------------------------------------------------------------------------
# Specialist runner entry point
# ---------------------------------------------------------------------------


def run(state: dict[str, Any], /) -> dict[str, Any]:
    """Entry point for the ExpertRoutingSpecialist.

    For EXPERTISE queries ("who is the expert on Kubernetes?"):
      1. Extract the concept name from the query
      2. Use the find_expert tool to locate entities with expertise
      3. Return expert entities with their expertise weights
    """
    state = dict(state)
    query = state.get("query", "")
    qt = state.get("query_type", "")

    if qt != "EXPERTISE":
        return {
            "specialist": "ExpertRoutingSpecialist",
            "mode": "not_expertise",
            "results": [],
            "error": "Query type is not EXPERTISE",
        }

    # Extract the concept name from the query
    # Patterns: "who is the expert on X", "who is a specialist in X",
    #          "which professor published on X"
    q_lower = query.lower()

    concept_name: str | None = None
    for pattern, _key in [
        ("who is the expert on", "expert_on"),
        ("who is a specialist in", "specialist_in"),
        ("who knows about", "knows_about"),
        ("which professor published on", "professor_published"),
        ("which expert wrote about", "expert_wrote"),
    ]:
        if pattern in q_lower:
            # Extract the term after the pattern
            after = q_lower.split(pattern)[1].split("?")[0].split(".")[0].strip()
            # Take the first noun phrase (simple heuristic: first word group)
            concept_name = after.split()[0] if after else None
            break

    # Use the find_expert tool if we have a concept name
    if concept_name:
        expert_result = find_expert(concept_name=concept_name)
        output = {
            "specialist": "ExpertRoutingSpecialist",
            "mode": "expert_search",
            "results": expert_result,
        }
    else:
        # Fallback: return a generic expert search result
        output = {
            "specialist": "ExpertRoutingSpecialist",
            "mode": "no_pattern_match",
            "results": {
                "success": False,
                "error": "Could not extract concept name from query",
            },
        }

    return output
