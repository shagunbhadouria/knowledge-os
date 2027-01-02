"""Parsing, ranking and formatting for EXPERTISE questions."""

from __future__ import annotations

import re
from typing import Any

_EXPERT_CONCEPT_PATTERNS = (
    re.compile(r"\bwho\s+knows\s+(?:the\s+)?most\s+about\s+(.+)", re.IGNORECASE),
    re.compile(r"\bwho\s+knows\s+about\s+(.+)", re.IGNORECASE),
    re.compile(r"\bwho\s+is\s+(?:the\s+)?expert\s+on\s+(.+)", re.IGNORECASE),
    re.compile(r"\bwho\s+is\s+(?:a\s+)?specialist\s+in\s+(.+)", re.IGNORECASE),
    re.compile(r"\bwhich\s+expert\s+wrote\s+about\s+(.+)", re.IGNORECASE),
    re.compile(r"\bwhich\s+professor\s+published\s+on\s+(.+)", re.IGNORECASE),
)


def expert_concept(query: str) -> str | None:
    """Extract the full concept phrase from an expertise question."""

    for pattern in _EXPERT_CONCEPT_PATTERNS:
        match = pattern.search(query)
        if not match:
            continue
        phrase = re.split(r"[?!.,;]", match.group(1), maxsplit=1)[0].strip()
        phrase = re.sub(r"^(?:the|a|an)\s+", "", phrase, flags=re.IGNORECASE)
        phrase = phrase.strip()
        return phrase or None
    return None


def rank_experts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Combine repeated/aliased rows by canonical name and rank by score."""

    merged: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = str(row.get("entity_name") or row.get("canonical_name") or "").strip()
        if not name:
            continue
        key = name.casefold()
        score = float(row.get("contribution_score") or 0.0)
        count = int(row.get("contribution_count") or 0)
        unvetted = bool(row.get("unvetted", False))
        entry = merged.get(key)
        if entry is None:
            merged[key] = {
                "entity_name": name,
                "contribution_score": score,
                "contribution_count": count,
                "unvetted": unvetted,
            }
            continue
        entry["contribution_score"] += score
        entry["contribution_count"] += count
        entry["unvetted"] = bool(entry["unvetted"]) or unvetted
    return sorted(
        merged.values(), key=lambda row: row["contribution_score"], reverse=True
    )


def expert_evidence(
    experts: list[dict[str, Any]], concept: str
) -> list[dict[str, Any]]:
    """Turn ranked expert rows into evidence items with the privacy marker."""

    items: list[dict[str, Any]] = []
    for row in experts:
        name = str(row["entity_name"])
        score = float(row["contribution_score"])
        unvetted = bool(row.get("unvetted", False))
        items.append(
            {
                "id": f"entity:{name}",
                "node_type": "Entity",
                "text": (
                    f"{name} has expertise in {concept} "
                    f"with a score of {score:g} out of 100."
                ),
                "score": score,
                "origin": "expertise",
                "properties": {
                    "name": name,
                    "canonical_name": name,
                    "concept": concept,
                    "contribution_score": score,
                    "contribution_count": int(row.get("contribution_count") or 0),
                    "unvetted": unvetted,
                },
            }
        )
    return items


def expert_answer(evidence: list[dict[str, Any]], concept: str | None) -> str:
    """Answer text with one ranked sentence per expert, or an abstention."""

    if evidence:
        return "\n".join(str(item["text"]) for item in evidence)
    return f"No information found about experts for {concept or 'this question'}."


__all__ = ["expert_answer", "expert_concept", "expert_evidence", "rank_experts"]
