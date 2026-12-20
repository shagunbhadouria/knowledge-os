"""SSE streaming for /query/stream (Blueprint 2.4).

One answer pipeline: the stream calls `process_query`, the same function the
JSON endpoint calls, and streams the answer it produced. It used to run its
own retrieval, build a different answer, drop whitespace-only tokens and send
a hardcoded confidence breakdown.

Events emitted, in order: retrieval_context, token, hallucination_check,
complete, done. The token events carry the answer as produced; no chunk is
dropped, so words cannot be glued together.
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

#: Characters per token event. The answer is already final here; these are
#: display chunks, not model tokens.
_TOKEN_CHUNK_CHARS = 40


def sse(event: str, data: dict[str, Any]) -> str:
    """One SSE message: `data: <json>` followed by a blank line."""

    return f"data: {json.dumps({'event': event, **data})}\n\n"


def _context_events(result: dict[str, Any]) -> list[str]:
    """The agent_status and retrieval_context events."""

    fused = list(result.get("fused_results") or [])
    query_type = result.get("query_type", "FACTUAL")
    return [
        sse(
            "agent_status",
            {
                "agents_used": list(result.get("agents_used", [])),
                "query_type": query_type,
            },
        ),
        sse(
            "retrieval_context",
            {"query_type": query_type, "results_count": len(fused)},
        ),
    ]


def _token_events(answer: str) -> list[str]:
    return [
        sse("token", {"text": answer[start : start + _TOKEN_CHUNK_CHARS]})
        for start in range(0, len(answer), _TOKEN_CHUNK_CHARS)
    ]


def _complete_events(result: dict[str, Any], answer: str) -> list[str]:
    guard = result.get("guard") or {}
    return [
        sse(
            "hallucination_check",
            {
                "claims_checked": int(guard.get("claims_checked", 0)),
                "claims_rejected": int(guard.get("claims_rejected", 0)),
                "support_ratio": float(guard.get("support_ratio", 1.0)),
            },
        ),
        sse(
            "complete",
            {
                "answer": answer,
                "citations": result.get("citations", []),
                "confidence": result.get("confidence"),
                "confidence_breakdown": result.get("confidence_breakdown", {}),
                "agents_used": list(result.get("agents_used", [])),
                "stripped_count": result.get("answer_stripped_count", 0),
                "answer_mode": result.get("answer_mode", "graph"),
                "web_sources": list(result.get("web_sources", [])),
            },
        ),
        sse("done", {}),
    ]


async def stream_query(
    question: str, filters: dict[str, str | None] | None = None
) -> AsyncGenerator[str, None]:
    """Stream the answer for one question as Blueprint 2.4 SSE events."""

    from app.query.evidence_markers import parse_evidence_markers
    from app.query.service import process_query
    from app.shared.logger import get_logger

    logger = get_logger(__name__)
    try:
        result = await process_query(question, filters=filters)
    except Exception as exc:  # noqa: BLE001 - surfaced to the client, then stop
        logger.warning("stream_query_failed", error=str(exc))
        yield sse("error", {"code": "QUERY_FAILED", "message": str(exc)})
        return

    # After generation, parse evidence markers and strip unsupported sentences.
    raw_answer = str(result.get("answer") or "")
    validated, stripped = parse_evidence_markers(
        raw_answer, result.get("fused_results") or []
    )
    result["answer_stripped_count"] = stripped
    from app.shared.logger import get_logger

    logger = get_logger(__name__)
    logger.info("stream_query_stripped", stripped_count=stripped)

    events = [
        *_context_events(result),
        *_token_events(raw_answer),
        *_complete_events(result, validated),
    ]
    for event in events:
        yield event


__all__ = ["sse", "stream_query"]
