"""Rule-based query-type classifier for Phase 7 retrieval.

Rule R-54: pure deterministic rules, no LLM calls, no external API.
Classifies a user query into one of several types that determine how
the retrieval pipeline proceeds (e.g. simple-query bypass, agent routing).

Phase 7 contract: input string → query_type label.
LLM criteria are NOT VERIFIABLE (constraint) — this module uses only
lower-case phrase matching and token sets.
"""

from __future__ import annotations

from typing import Literal

QueryType = Literal[
    "simple",
    "causal",
    "temporal",
    "semantic",
    "concept",
    "list",
    "unknown",
]


# ---------------------------------------------------------------------------
# Deterministic phrase lists (no LLM, no API key required)
# ---------------------------------------------------------------------------

# Keywords that indicate a causal "why" question
_CAUSAL_PHRASES = frozenset(
    {
        "why",
        "cause",
        "reason",
        "led to",
        "cause of",
        "triggered",
        "decided to",
        "decided that",
        "move away from",
        "switch to",
    }
)

# Keywords that indicate temporal "when" or "since when" questions
_TEMPORAL_PHRASES = frozenset(
    {
        "when",
        "since when",
        "over time",
        "changed over",
        "historical",
        "valid from",
        "valid until",
        "time period",
    }
)

# Keywords that indicate a pure similarity / concept lookup
_SEMANTIC_PHRASES = frozenset(
    {
        "similar",
        "related to",
        "about",
        "explain",
        "what is",
        "tell me about",
    }
)

# Keywords that indicate a list request
_LIST_PHRASES = frozenset({"list", "show me", "give me", "all"})


# ---------------------------------------------------------------------------


def classify_query_type(question: str) -> QueryType:
    """Classify a user query into a query type using deterministic rules.

    The classification is entirely rule-based — no model calls, no API
    keys, no non-deterministic behaviour. This enables the simple-query
    bypass in Phase 7b.

    Rules are evaluated in priority order (first match wins):

    1. "list" keywords → "list"
    2. Temporal question words ("when", "since when") → "temporal"
    3. Causal question words ("why", "cause", "reason") → "causal"
    4. Semantic similarity / "what is" → "semantic"
    5. Default → "unknown"

    Parameters:
        question: the user's query string.

    Returns one of the QueryType literals.
    """
    q = question.strip().lower()

    # Rule 1: list request
    if any(token in q for token in _LIST_PHRASES):
        return "list"

    # Rule 2: temporal question words
    if any(token in q for token in _TEMPORAL_PHRASES):
        return "temporal"

    # Rule 3: causal question words
    if any(token in q for token in _CAUSAL_PHRASES):
        return "causal"

    # Rule 4: semantic / "what is"
    if any(token in q for token in _SEMANTIC_PHRASES):
        return "semantic"

    # Default
    return "unknown"


def is_simple_query(question: str) -> bool:
    """Return True if the query is a simple lookup that can bypass
    the full LangGraph agent pipeline.

    Simple queries are typically "what is X" or "list Y" type questions
    that can be answered by hybrid retrieval + RRF alone.
    """
    q = question.strip().lower()
    # Simple if it's a "what is" or "who is" or list, or has no
    # causal/temporal verbs that would need graph traversal
    if classify_query_type(q) in ("list", "semantic"):
        return True
    # Very short questions are also simple
    if len(q.split()) <= 4:
        return True
    return False


__all__ = ["classify_query_type", "is_simple_query", "QueryType"]
