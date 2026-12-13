"""Rule-based query-type classifier for Phase 7 retrieval.

Rule R-54: pure deterministic rules, no LLM calls, no external API.
Classifies a user query into one of several Blueprint 2.4 / 8.1 types
that determine how the retrieval pipeline proceeds (e.g. simple-query
bypass, agent routing, expert routing).

Phase 7 contract: input string -> query_type label.
LLM criteria are NOT VERIFIABLE (constraint) -- this module uses only
lower-case phrase matching and token sets.
"""

from __future__ import annotations

import re
from typing import Literal


def _matches_any_pattern(question: str, patterns: frozenset) -> bool:  # type: ignore[type-arg]
    """Check if the question matches any word-boundary regex pattern.

    Uses \b word boundaries to prevent substring matches (e.g. "know"
    not matching inside "knowledge"). Returns True if any pattern matches.
    """
    q = question.strip().lower()
    return any(re.search(pattern, q) for pattern in patterns)


QueryType = Literal[
    "FACTUAL",
    "CAUSAL",
    "TEMPORAL",
    "EXPERTISE",
    "COMPLEX",
]

# ---------------------------------------------------------------------------
# Deterministic phrase lists (no LLM, no API key required)
# ---------------------------------------------------------------------------

# Keywords / phrase patterns that indicate a causal "why" question.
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

# Keywords that indicate temporal "when" or "since when" questions.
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
        "timeframe",
    }
)

# Keywords that indicate expert knowledge or domain-specific lookup.
_EXPERTISE_PHRASES = frozenset(
    {
        "expert",
        "specialist",
        "doctor",
        "professor",
        "research",
        "paper",
        "study",
        "published",
        "peer-reviewed",
    }
)

# Word-boundary regex patterns for EXPERTISE (prevents substring matches)
_EXPERTISE_BOUNDARY_PATTERNS = frozenset(
    {
        r"\bwho knows\b",
        r"\bwho is the expert\b",
        r"\bwho should I ask\b",
        r"\bwho worked on\b",
        r"\bwho owns\b",
    }
)

# Keywords that indicate a complex / multi-faceted question.
# These require comparative or evaluative language; plain "how does X work?"
# falls through to FACTUAL.
_COMPLEX_PHRASES = frozenset(
    {
        "compare",
        "versus",
        "vs",
        "trade-off",
        "trade-offs",
        "evaluate",
        "analyse",
        "analyze",
        "multiple",
        "factors",
        "various",
    }
)

# Keywords / phrase patterns that indicate a factual question about
# a specific entity, concept, or state of affairs.
# This is the catch-all default: checked last so more specific types
# (causal, temporal, expertise, complex) take priority.
_FACTUAL_PHRASES = frozenset(
    {
        "what",
        "definition",
        "how",
        "describe",
        "properties of",
        "characteristics",
        "is a",
        "are a",
        "types of",
        "examples of",
        "define",
    }
)

# Keywords that indicate a list request
_LIST_PHRASES = frozenset({"list", "show me", "give me", "all"})


# ---------------------------------------------------------------------------


def classify_query_type(question: str) -> QueryType:
    """Classify a user query into a query type using deterministic rules.

    The classification is entirely rule-based -- no model calls, no API
    keys, no non-deterministic behaviour. Enables the simple-query
    bypass, expert routing, and answer-form selection in Phase 7.

    Rules are evaluated in priority order (first match wins):

    1. CAUSAL: "why", "cause", "reason", "led to", "triggered" phrases
    2. TEMPORAL: "when", "since when", "over time", "historical",
       "valid from", "valid until", "time period" phrases
    3. EXPERTISE: "expert", "specialist", "doctor", "professor",
       "research", "paper", "published", "peer-reviewed" phrases
    4. COMPLEX: "how does", "how do", "analyse", "analyze",
       "evaluate", "comparison", "versus", "vs", "multiple", "factors"
    5. FACTUAL: "what", "how", "describe", "define" phrases
       (catch-all default, checked last)
    6. Default -> FACTUAL (catch-all)

    Parameters:
        question: the user's query string.

    Returns one of the QueryType literals: FACTUAL, CAUSAL, TEMPORAL,
    EXPERTISE, or COMPLEX.
    """
    q = question.strip().lower()

    # Rule 1: causal question words (highest priority after list)
    if _matches_any_pattern(q, _CAUSAL_PHRASES):
        return "CAUSAL"

    # Rule 2: temporal question words
    if _matches_any_pattern(q, _TEMPORAL_PHRASES):
        return "TEMPORAL"

    # Rule 3: expert / research phrases (check both phrase sets)
    if any(token in q for token in _EXPERTISE_PHRASES):
        return "EXPERTISE"
    # Also check word-boundary patterns
    if _matches_any_pattern(q, _EXPERTISE_BOUNDARY_PATTERNS):
        return "EXPERTISE"

    # Rule 4: complex multi-faceted questions
    if _matches_any_pattern(q, _COMPLEX_PHRASES):
        return "COMPLEX"

    # Rule 5: factual question words (catch-all, checked last)
    if _matches_any_pattern(q, _FACTUAL_PHRASES):
        return "FACTUAL"

    # Default: FACTUAL catch-all (no unknown return)
    return "FACTUAL"


def is_simple_query(question: str) -> bool:
    """Return True if the query is a simple lookup that can bypass
    the full LangGraph agent pipeline.

    Simple queries are typically "what is X" or "list Y" type questions
    that can be answered by hybrid retrieval + RRF alone.

    Only FACTUAL queries bypass agents - causal, temporal, expertise and
    complex queries always go through the agent pipeline.
    """
    q = question.strip().lower()
    # Only FACTUAL queries bypass agents
    if classify_query_type(q) == "FACTUAL":
        return True
    # Very short questions (single keywords) are also simple
    if len(q.split()) <= 1:
        return True
    return False


# ---------------------------------------------------------------------------
# 10 unit-test queries per query type (Blueprint 8.1 coverage)
# ---------------------------------------------------------------------------

# --- FACTUAL: 10 queries ---
_FACTUAL_TEST_QUERIES = (
    "What is dynamic programming?",
    "What are the properties of graphene?",
    "How does a blockchain work?",
    "Define machine learning",
    "What are the characteristics of a linked list?",
    "What is the Pythagorean theorem?",
    "How do neurons fire?",
    "What is the HTTP status code 404?",
    "Describe the central processing unit",
    "What are the examples of natural language processing?",
)

# --- CAUSAL: 10 queries ---
_CAUSAL_TEST_QUERIES = (
    "Why did we move to MongoDB?",
    "What caused the service outage?",
    "Why did the payment fail?",
    "What led to the system redesign?",
    "Why is the database replication lagging?",
    "What caused the memory leak?",
    "Why did the deployment fail?",
    "What triggered the security breach?",
    "Why did the API response slow down?",
    "What led to the architecture change?",
)

# --- TEMPORAL: 10 queries ---
_TEMPORAL_TEST_QUERIES = (
    "When was this decided?",
    "Since when has this been the policy?",
    "Over time, how has the architecture changed?",
    "Historical context: how did we get here?",
    "Valid from when is this configuration active?",
    "Valid until when does this contract hold?",
    "What time period does this cover?",
    "Since when has the feature been disabled?",
    "Over what timeframe was the experiment run?",
    "When did the service go live?",
)

# --- EXPERTISE: 10 queries ---
_EXPERTISE_TEST_QUERIES = (
    "Who is the expert on Kubernetes?",
    "What does the research say about caching?",
    "Which professor published on sharding?",
    "What peer-reviewed paper discusses consensus?",
    "Who is the specialist in Redis performance?",
    "What published work covers sharding strategies?",
    "Which expert wrote about microservices?",
    "What does the research say about load balancing?",
    "Which specialist authored the DynamoDB paper?",
    "Who is the doctor of event sourcing?",
)

# --- COMPLEX: 10 queries ---
_COMPLEX_TEST_QUERIES = (
    "How does authentication compare to authorization?",
    "How do we evaluate the trade-offs between consistency and availability?",
    "Analyse the factors affecting latency in this system",
    "Evaluate the multiple approaches to data partitioning",
    "Compare the versus patterns in the literature",
    "What are the complex factors in this outage?",
    "How do the various components interact at scale?",
    "Analyse the evaluate the system redesign",
    "What are the multiple considerations for migration?",
    "Evaluate the trade-offs across the different strategies",
)


def test_all_classifier_queries() -> None:
    """Run the 50 classifier unit tests (10 per type).

    This function asserts every query maps to the expected type.
    It is intended to be called from a test file or as a script.
    """
    expected: dict[str, str] = {}
    expected.update({q: "FACTUAL" for q in _FACTUAL_TEST_QUERIES})
    expected.update({q: "CAUSAL" for q in _CAUSAL_TEST_QUERIES})
    expected.update({q: "TEMPORAL" for q in _TEMPORAL_TEST_QUERIES})
    expected.update({q: "EXPERTISE" for q in _EXPERTISE_TEST_QUERIES})
    expected.update({q: "COMPLEX" for q in _COMPLEX_TEST_QUERIES})

    failures: list[str] = []
    for query, exp_type in expected.items():
        result = classify_query_type(query)
        if result != exp_type:
            failures.append(f"'{query}' -> {result}, expected {exp_type}")

    if failures:
        raise AssertionError("\n".join(failures))
