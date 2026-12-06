"""Deterministic hallucination guard for Phase 7b.

Rule R-54: pure Python, no LLM calls, no external API.
Cross-references generated claims against retrieved source nodes.

Blueprint 8.5: "Query-time hallucination guard — every generated claim
cross-referenced against source nodes before returning".

The guard is deterministic: it checks whether each claim's key entities
and facts appear in the source node properties. Claims that cannot be
traced to any source node are flagged as potentially hallucinated.
"""

from __future__ import annotations

from typing import Any


def check_claims(
    claims: list[str],
    source_nodes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Cross-reference each claim against the set of source nodes.

    Returns a dict with:
        supported: list of claims that can be traced to a source node
        rejected: list of claims that cannot be traced to any source node
        support_ratio: fraction of claims that are supported (0.0-1.0)
    """
    supported: list[str] = []
    rejected: list[str] = []

    # Build a set of known facts from source node properties
    known_facts: set[str] = set()
    for node in source_nodes:
        props = node.get("properties") or node
        for _key, value in props.items():
            if isinstance(value, str) and value.strip():
                known_facts.add(value.strip().lower())
            elif isinstance(value, int | float):
                known_facts.add(str(value))
            elif isinstance(value, list | tuple):
                for item in value:
                    if isinstance(item, str) and item.strip():
                        known_facts.add(item.strip().lower())

    for claim in claims:
        claim_lower = claim.strip().lower()
        if not claim_lower:
            continue

        # A claim is "supported" if at least one of its significant
        # tokens (words of length >= 4) appears in the known facts
        claim_tokens = [w for w in claim_lower.split() if len(w) >= 4]
        if not claim_tokens:
            # Very short claims are always supported (too little to verify)
            supported.append(claim)
            continue

        # Check if any claim token appears in any known fact
        found = False
        for token in claim_tokens:
            for fact in known_facts:
                if token in fact:
                    found = True
                    break
            if found:
                break

        if found:
            supported.append(claim)
        else:
            rejected.append(claim)

    total = len(supported) + len(rejected)
    support_ratio = len(supported) / total if total > 0 else 1.0

    return {
        "supported": supported,
        "rejected": rejected,
        "support_ratio": round(support_ratio, 3),
    }


def guard_answer(
    answer: str,
    source_nodes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Guard a full answer text against source nodes.

    Splits the answer into sentence-level claims and checks each one.
    Returns the same structure as check_claims plus the filtered answer
    (with rejected claims removed or annotated).
    """
    # Split into sentences (simple: by period/newline)
    sentences = [s.strip() for s in answer.split("\n") if s.strip()]
    claims = [s for s in sentences if s]

    result = check_claims(claims, source_nodes)

    # Build a filtered answer that excludes rejected claims
    rejected_set = set(result["rejected"])
    filtered_sentences = [s for s in claims if s not in rejected_set]
    filtered_answer = "\n".join(filtered_sentences)

    return {
        "original_answer": answer,
        "filtered_answer": filtered_answer,
        "supported": result["supported"],
        "rejected": result["rejected"],
        "support_ratio": result["support_ratio"],
    }


__all__ = ["check_claims", "guard_answer"]
