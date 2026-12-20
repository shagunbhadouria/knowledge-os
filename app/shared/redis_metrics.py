"""Per-minute Redis command counters logged with structlog (DEP-1).

The Upstash free tier allows 500K commands/month. Logging a summary once
per minute keeps command volume visible without adding Redis traffic.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable

from app.shared.logger import get_logger

logger = get_logger(__name__)

_WINDOW_SECONDS = 60.0


class RedisCommandCounter:
    """Count Redis commands and log one summary per window."""

    def __init__(
        self,
        *,
        window_seconds: float = _WINDOW_SECONDS,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._window = window_seconds
        self._now = now
        self._started: float | None = None
        self._counts: Counter[str] = Counter()
        self._total = 0

    def _emit(self) -> None:
        logger.info(
            "redis.commands_per_minute",
            commands_per_minute=self._total,
            by_command=dict(self._counts),
            window_seconds=self._window,
        )
        self._counts.clear()
        self._total = 0

    def record(self, command: str) -> None:
        """Record one command, emitting the summary at each window edge."""

        now = self._now()
        if self._started is None:
            self._started = now
        elif now - self._started >= self._window:
            self._emit()
            self._started = now
        self._counts[command] += 1
        self._total += 1


_counter = RedisCommandCounter()


def record_redis_command(command: str) -> None:
    """Count one Redis command in the process-wide minute window."""

    _counter.record(command)


def reset_redis_command_metrics() -> None:
    """Reset the process-wide counter (tests / new process)."""

    global _counter
    _counter = RedisCommandCounter()


__all__ = [
    "RedisCommandCounter",
    "record_redis_command",
    "reset_redis_command_metrics",
]
