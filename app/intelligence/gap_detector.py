"""Knowledge gap detection.

Blueprint 8.2 / Phase 9: list knowledge gaps (unanswered questions).
"""

from __future__ import annotations

from typing import Any

from app.shared.logger import get_logger

logger = get_logger(__name__)


async def list_gaps(limit: int = 50) -> list[dict[str, Any]]:
    """List knowledge gaps via the repository layer."""
    from app.graph import repository

    rows = await repository.list_unanswered_questions(limit=limit)
    return rows
