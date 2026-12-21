from __future__ import annotations

import re
from typing import Literal


def _matches_any_pattern(question: str, patterns: frozenset) -> bool:  # type: ignore[type-arg]
    """Check if the question matches any word-boundary regex pattern.
    Wraps each phrase in \b word boundaries to prevent substring
    matches (e.g. "cause" not matching inside "because").
    """
    q = question.strip().lower()
    result = False
    for pattern in patterns:
        if "\\b" in pattern:
            if re.search(pattern, q):
                result = True
                break
        else:
            if re.search(r"\b" + re.escape(pattern) + r"\b", q):
                result = True
                break
    return result


QueryType = Literal[
    "FACTUAL",
    "CAUSAL",
    "TEMPORAL",
    "EXPERTISE",
    "COMPLEX",
]

# Deterministic phrase lists (no LLM, no API key required)
# ---------------------------------------------------------------------------

# Keywords / phrase patterns that indicate a causal "why" question.
_CAUSAL_PHRASES = frozenset(
    {
        "why",
        "cause",
        "caused",
        "causes",
        "causing",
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
        "experts",
        "expertise",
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


def _is_expertise(q: str) -> bool:
    """True when the query uses either expertise phrase set."""
    return _matches_any_pattern(q, _EXPERTISE_PHRASES) or _matches_any_pattern(
        q, _EXPERTISE_BOUNDARY_PATTERNS
    )


def classify_query_type(question: str) -> QueryType:
    """Classify a query by fixed rules, first match wins.
    Priority: CAUSAL, TEMPORAL, EXPERTISE, COMPLEX, FACTUAL. No model
    calls and no API key are used.
    """
    q = question.strip().lower()
    if _matches_any_pattern(q, _CAUSAL_PHRASES):
        return "CAUSAL"
    if _matches_any_pattern(q, _TEMPORAL_PHRASES):
        return "TEMPORAL"
    if _is_expertise(q):
        return "EXPERTISE"
    if _matches_any_pattern(q, _COMPLEX_PHRASES):
        return "COMPLEX"
    if _matches_any_pattern(q, _FACTUAL_PHRASES):
        return "FACTUAL"
    return "FACTUAL"


_SYSTEM_META_PHRASES = frozenset(
    {
        "how many sources",
        "how many documents",
        "how many decisions",
        "how many concepts",
        "how many entities",
        "workspace status",
        "node counts",
        "graph stats",
    }
)


def is_system_meta_question(question: str) -> bool:
    """True when the question is about the knowledge graph itself.
    Such questions are answered from stat queries (existing endpoints),
    not from retrieval, so irrelevant chunks never reach the LLM.
    """
    q = question.strip().lower()
    return _matches_any_pattern(q, _SYSTEM_META_PHRASES)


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
