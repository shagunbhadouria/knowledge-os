"""Structured logging configuration for OmniRAG.

Rule R-42: log structured data, never formatted strings. Rule R-43: no
print()/console.log anywhere — everything goes through the logger
configured here. Rule R-NEW (Blueprint 2.1): every log entry carries
timestamp, level, service, correlation_id, event.

All other modules do:

    from app.shared.logger import get_logger
    logger = get_logger(__name__)
    logger.info("user.login", user_id=user.id, duration_ms=elapsed)

Never configure structlog more than once per process — call
configure_logging() exactly once, at startup (app/server.py).
"""

from __future__ import annotations

import logging
import sys
import uuid

import structlog

from app.config import get_settings

_SERVICE_NAME = "omnirag-api"

_configured = False


def configure_logging() -> None:
    """Configure structlog + stdlib logging. Idempotent — safe to call
    more than once (later calls are a no-op) so importing this module
    in tests doesn't double-configure."""

    global _configured
    if _configured:
        return

    settings = get_settings()

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=settings.log_level.upper(),
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            _add_service_name,
            _add_correlation_id,
            _add_event_type,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping()[settings.log_level.upper()]
        ),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )

    _configured = True


def _add_service_name(
    logger: object, method_name: str, event_dict: structlog.typing.EventDict
) -> structlog.typing.EventDict:
    """Attach the fixed service name to every log entry (Rule R-NEW)."""

    event_dict["service"] = _SERVICE_NAME
    return event_dict


def _add_correlation_id(
    logger: object, method_name: str, event_dict: structlog.typing.EventDict
) -> structlog.typing.EventDict:
    """Attach correlation_id from structlog context to every log entry
    (Rule R-NEW). Reads the ID bound during request dispatch."""

    correlation_id = event_dict.get("correlation_id")
    if correlation_id:
        event_dict["correlation_id"] = str(correlation_id)
    else:
        # Fallback: generate a new ID if none is bound (e.g. startup logs)
        event_dict["correlation_id"] = str(uuid.uuid4())
    return event_dict


def _add_event_type(
    logger: object, method_name: str, event_dict: structlog.typing.EventDict
) -> structlog.typing.EventDict:
    """Preserve the original event name (Rule R-NEW).

    The event name passed as the first argument to the logger call
    (e.g. "request.start") must remain in event_dict["event"]. Do NOT
    overwrite it with the log level or method name.
    """

    # Ensure the event key exists (structlog sets it from the first arg)
    if "event" not in event_dict:
        event_dict["event"] = method_name
    return event_dict


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a structlog logger bound to the calling module's name.

    Ensures configure_logging() has run first — modules can safely call
    get_logger(__name__) at import time without ordering concerns,
    since configure_logging() is itself idempotent.
    """

    configure_logging()
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(name)
    return logger
