"""Simple metrics/observability helpers for OmniRAG.

Rule R-48 layer 5: pure data/contract, no business logic. No DB, no Redis
references beyond what the caller passes in. Used by routes and middleware
to record request latency and error counts.

All numbers are in-memory per-process (Phase 9 scope — a Prometheus
adapter can be added later without changing these signatures).
"""

from __future__ import annotations

from typing import Any


class MetricsRecorder:
    """In-process metrics recorder for request latency and counts.

    Usage (in a FastAPI middleware or route):
        recorder = get_instance()
        recorder.record_request(latency_ms, status_code)
        recorder.record_query_latency(query_type, latency_ms)
    """

    def __init__(self) -> None:
        # {endpoint: count of requests}
        self._request_count: dict[str, int] = {}
        # {endpoint: sum of latency_ms}
        self._request_latency: dict[str, float] = {}
        # {endpoint: count of 4xx errors}
        self._client_error_count: dict[str, int] = {}
        # {endpoint: count of 5xx errors}
        self._server_error_count: dict[str, int] = {}

    def record_request(
        self, endpoint: str, latency_ms: float, status_code: int
    ) -> None:
        """Record a request's latency and status for the given endpoint."""
        self._request_count[endpoint] = self._request_count.get(endpoint, 0) + 1
        self._request_latency[endpoint] = (
            self._request_latency.get(endpoint, 0) + latency_ms
        )  # noqa: E501
        if 400 <= status_code < 500:
            self._client_error_count[endpoint] = (
                self._client_error_count.get(endpoint, 0) + 1
            )  # noqa: E501
        elif 500 <= status_code < 600:
            self._server_error_count[endpoint] = (
                self._server_error_count.get(endpoint, 0) + 1
            )  # noqa: E501

    def record_query_latency(self, query_type: str, latency_ms: float) -> None:
        """Record latency for a database/query operation by type."""
        key = f"query:{query_type}"
        self._request_count[key] = self._request_count.get(key, 0) + 1
        self._request_latency[key] = self._request_latency.get(key, 0) + latency_ms  # noqa: E501

    def get_stats(self) -> dict[str, Any]:
        """Return a serialisable snapshot of current metrics."""
        return {
            "request_count": dict(self._request_count),
            "request_latency_ms": {
                k: round(v, 2) for k, v in self._request_latency.items()
            },
            "client_error_count": dict(self._client_error_count),
            "server_error_count": dict(self._server_error_count),
        }

    def reset(self) -> None:
        """Clear all metrics (useful for test process isolation)."""
        self._request_count.clear()
        self._request_latency.clear()
        self._client_error_count.clear()
        self._server_error_count.clear()


# Singleton instance — modules import this once per process.
# FastAPI lifespan or middleware can reference the same instance.
_metrics_instance: MetricsRecorder | None = None


def get_instance() -> MetricsRecorder:
    """Return the process-wide MetricsRecorder singleton."""
    global _metrics_instance
    if _metrics_instance is None:
        _metrics_instance = MetricsRecorder()
    return _metrics_instance
