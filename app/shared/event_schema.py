"""UnifiedEvent: the one internal shape every source is normalised to
before it touches MongoDB, Redis or (Phase 6) the graph.

Blueprint 1.2: "every source converted to the same internal format
before touching the graph". Lives in its own module instead of
app/shared/schemas.py because that file sits at 259/300 lines (R-16)
and these models are consumed by ingestion, entity resolution and the
graph writer - a genuinely shared, cross-feature type (R-33).
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class SourceType(StrEnum):
    """Blueprint 2.3 raw_events.source_type."""

    GITHUB = "github"
    SLACK = "slack"
    FILE = "file"


class PrivacyLevel(StrEnum):
    """Blueprint 2.3 raw_events.privacy_level - four levels, ordered
    least to most restrictive (see PRIVACY_LEVEL_ORDER)."""

    PUBLIC_KNOWLEDGE = "public_knowledge"
    INTERNAL_KNOWLEDGE = "internal_knowledge"
    SENSITIVE_PERSONAL = "sensitive_personal"
    HR_MATTER = "hr_matter"


class ProcessingState(StrEnum):
    """Blueprint 2.3 raw_events.processing_status. A StrEnum so members
    compare equal to the plain strings already stored in MongoDB and
    accepted by the Phase 3 repository's ProcessingStatus Literal."""

    PENDING = "pending"
    PROCESSED = "processed"
    FAILED = "failed"
    EXCLUDED_PRIVATE = "excluded_private"


class UnifiedEvent(BaseModel):
    """Normalised event. `external_id` is the deduplication key
    (Blueprint 2.3): unique per real-world thing, stable across webhook
    redeliveries.

    `author` is the handle/name as the source reports it (GitHub login,
    Slack user id, uploader email) - Phase 6 entity resolution decides
    who that actually is. `parent_external_id` carries thread structure
    (Slack thread parent, PR a review comment belongs to).
    """

    source_type: SourceType
    external_id: str = Field(min_length=1)
    event_type: str = Field(min_length=1)
    content: str
    author: str | None = None
    occurred_at: datetime
    url: str | None = None
    parent_external_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
