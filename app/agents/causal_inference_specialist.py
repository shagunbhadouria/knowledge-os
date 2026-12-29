"""Causal Inference Specialist for CAUSAL queries.

Handles "why" questions (Why did we move to MongoDB? What caused the outage?).
Uses the find_causal_chain tool to traverse CAUSED edges from Decision nodes,
enabling the agent to trace causal paths through the knowledge graph.
"""

from __future__ import annotations

import re
from typing import Any

from app.agents.tools import find_causal_chain

# ---------------------------------------------------------------------------
# Helper: find causal chain from a Decision
# ---------------------------------------------------------------------------

NO_DECISION_KEYWORDS_ERROR = "No decision-related keywords found"


def decision_keywords_found(query_lower: str) -> bool:
    """Check if the query contains decision-related keywords."""
    keywords = ["why", "cause", "reason", "led to", "triggered"]
    return any(kw in query_lower for kw in keywords)


_WORD = re.compile(r"[a-z0-9]+")
_PLACEHOLDER_URL = re.compile(
    r"^https?://(?:www\.)?github\.com/example(?:/|$)", re.IGNORECASE
)


def _usable_source_url(value: str) -> str:
    return "" if _PLACEHOLDER_URL.search(value.strip()) else value.strip()


_QUERY_STOPWORDS = frozenset(
    "why did do does we our you your the and for with that this from move "
    "moved moving away to in on at by as an a it is are was were be or if "
    "so i what when who how which about into use used using choose chose "
    "chosen decide decided decision decisions make made".split()
)


def _query_tokens(query: str) -> set[str]:
    return {
        token
        for token in _WORD.findall(query.lower())
        if len(token) >= 3 and token not in _QUERY_STOPWORDS
    }


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


async def lookup_decision_by_keywords(query: str, driver: Any = None) -> str | None:
    """Look up the Decision whose statement best matches the query.

    Scores every Decision by meaningful word overlap and picks the highest
    score (newest wins a tie), instead of returning the first Decision
    sharing any word such as "move".
    """
    if driver is None:
        try:
            from app.database.neo4j import get_driver

            driver = get_driver()
        except Exception:  # noqa: BLE001
            return None
    if driver is None:
        return None

    tokens = _query_tokens(query)
    if not tokens:
        return None
    try:
        async with driver.session() as session:
            result = await session.run(
                "MATCH (d:Decision) "
                "RETURN d.uid AS uid, d.statement AS statement "
                "ORDER BY d.decided_at DESC"
            )
            rows = await result.data()
    except Exception:  # noqa: BLE001
        from app.shared.logger import get_logger

        get_logger(__name__).warning(
            "lookup_decision_by_keywords.failed", exc_info=True
        )
        return None

    best_uid: str | None = None
    best_score = 0
    for row in rows:
        statement = str(row.get("statement") or "")
        uid = row.get("uid")
        if uid is None:
            continue
        score = len(tokens & _words(statement))
        if score > best_score:
            best_score = score
            best_uid = str(uid)
    return best_uid


async def _find_causal_chain(
    decision_id: str, driver: Any = None, repository: Any = None
) -> dict[str, Any]:
    """Find the causal chain stemming from a Decision node.

    Returns the CAUSED edges and Concept nodes reachable from the Decision,
    enabling the agent to trace "why" paths through the knowledge graph.
    """
    try:
        chain = await find_causal_chain(
            decision_id=decision_id, driver=driver, repository=repository
        )
        if chain.get("success", False):
            return {
                "success": True,
                "causal_path": chain.get("caused_concepts", []),
                "decision_statement": chain.get("decision_statement", ""),
                "decision": chain.get("decision", {}),
                "superseding_decision": chain.get("superseding_decision"),
                "node_ids": chain.get("node_ids", []),
            }
        return {
            "success": False,
            "error": chain.get("error", "Unknown error finding causal chain"),
            "node_ids": [],
        }
    except Exception:  # noqa: BLE001
        return {
            "success": False,
            "error": "Exception finding causal chain",
            "node_ids": [],
        }


# ---------------------------------------------------------------------------
# Specialist runner entry point
# ---------------------------------------------------------------------------


def _bag(item: dict[str, Any]) -> dict[str, Any]:
    props = item.get("properties")
    return props if isinstance(props, dict) else item


def _sentence(text: str) -> str:
    text = text.strip()
    if text and not text.endswith((".", "!", "?")):
        return f"{text}."
    return text


def _find_reason_source(
    decision: dict[str, Any], fused: list[dict[str, Any]]
) -> tuple[dict[str, Any], str, str] | None:
    source_url = str(decision.get("source_url") or "").strip()
    statement_words = _words(str(decision.get("statement") or ""))
    best: tuple[dict[str, Any], str, str] | None = None
    best_score = 0
    for item in fused:
        node_type = str(item.get("node_type") or "")
        node_id = str(item.get("id") or "")
        if node_type != "Source" and not node_id.startswith("source:"):
            continue
        bag = _bag(item)
        text = str(
            item.get("text") or bag.get("content_preview") or bag.get("text") or ""
        ).strip()
        if not text:
            continue
        url = str(bag.get("url") or "").strip()
        if source_url and url == source_url:
            return item, text, url
        score = len(statement_words & _words(text))
        if score > best_score:
            best_score = score
            best = (item, text, url)
    return best


def _decision_item_id(
    fused: list[dict[str, Any]], statement: str, uid: object
) -> str | None:
    target = statement.strip()
    if isinstance(uid, str) and uid:
        wanted = f"decision:{uid}"
        if any(str(item.get("id")) == wanted for item in fused):
            return wanted
    for item in fused:
        node_type = str(item.get("node_type") or "")
        node_id = str(item.get("id") or "")
        if node_type == "Decision" or node_id.startswith("decision:"):
            if str(item.get("text") or "").strip() == target:
                return node_id
    return None


def _compose_causal_answer(
    chain_result: dict[str, Any],
    fused: list[dict[str, Any]],
    decision_id: str,
) -> tuple[str, list[str]]:
    decision = chain_result.get("decision")
    if not isinstance(decision, dict):
        decision = {}
    statement = str(
        chain_result.get("decision_statement") or decision.get("statement") or ""
    ).strip()
    if not statement:
        return "", []
    decided_by = str(decision.get("decided_by") or "").strip()
    if decided_by:
        sentences = [_sentence(f"{decided_by} decided: {statement}")]
    else:
        sentences = [_sentence(f"The decision was: {statement}")]
    citations = [f"decision:{decision_id}"]
    source = _find_reason_source(decision, fused)
    if source is not None:
        source_item, source_text, source_url = source
        usable_url = _usable_source_url(source_url)
        if usable_url:
            sentences.append(
                _sentence(f"The cited source {usable_url} states: {source_text}")
            )
        else:
            sentences.append(_sentence(f"The cited source states: {source_text}"))
        citations.append(str(source_item.get("id") or ""))
    superseding = chain_result.get("superseding_decision")
    if isinstance(superseding, dict):
        new_statement = str(superseding.get("statement") or "").strip()
        if new_statement:
            new_by = str(superseding.get("decided_by") or "").strip()
            if new_by:
                sentences.append(
                    _sentence(
                        f"A later decision by {new_by} superseded it: {new_statement}"
                    )
                )
            else:
                sentences.append(
                    _sentence(f"A later decision superseded it: {new_statement}")
                )
            sup_id = _decision_item_id(fused, new_statement, superseding.get("uid"))
            if sup_id:
                citations.append(sup_id)
    return " ".join(sentences), [c for c in dict.fromkeys(citations) if c]


async def _causal_traversal(state: dict[str, Any], decision_id: str) -> dict[str, Any]:
    chain_result = await _find_causal_chain(
        decision_id, state.get("driver"), state.get("repository")
    )
    fused = state.get("retrieved_context")
    context = fused if isinstance(fused, list) else []
    answer, citations = _compose_causal_answer(chain_result, context, decision_id)
    return {
        "specialist": "CausalInferenceSpecialist",
        "mode": "causal_traversal",
        "results": chain_result,
        "answer": answer,
        "citations": citations,
    }


async def run(state: dict[str, Any], /) -> dict[str, Any]:
    """Entry point for the CausalInferenceSpecialist."""
    state = dict(state)
    query = state.get("query", "")
    if state.get("query_type", "") != "CAUSAL":
        return {
            "specialist": "CausalInferenceSpecialist",
            "mode": "not_causal",
            "results": [],
            "error": "Query type is not CAUSAL",
        }
    decision_id = (
        await lookup_decision_by_keywords(query, state.get("driver"))
        if decision_keywords_found(query.lower())
        else None
    )
    if decision_id:
        return await _causal_traversal(state, decision_id)
    return {
        "specialist": "CausalInferenceSpecialist",
        "mode": "no_decision_found",
        "results": {"success": False, "error": NO_DECISION_KEYWORDS_ERROR},
    }
