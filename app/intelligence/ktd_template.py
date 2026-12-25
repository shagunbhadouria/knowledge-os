"""KTD template and deterministic (non-AI) content generator."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.config import get_settings

#: Trust tier assigned to newly generated KTDs
KTD_TRUST_TIER: str = "ai_draft"

#: How many approvals are required before a KTD can be promoted
KTD_APPROVALS_REQUIRED: int = 2

#: The template used when no LLM key is available (Blueprint non-AI fallback)
KTD_TEMPLATE = """\
Knowledge Transfer Document
=========================

Entity: {entity_name}
Last active: {last_active_at_formatted}
Inactivity trigger: {inactivity_days} days without activity

Summary
-------
This KTD was automatically generated because the entity has not been
active for {inactivity_days} days or more. The entity's last known
activity was on {last_active_at_formatted}.

Contribution history
--------------------
Concepts: {concepts}
Decisions: {decisions}

Current status
--------------
- Trust tier: ai_draft
- Approvals received: 0 / {approvals_required}
- Verification status: pending

Recommendation
--------------
Review this entity's knowledge contributions and either:
  - Promote the KTD to verified status (2 of 3 approvals required), or
  - Archive if the entity's knowledge is no longer relevant

---
Generated at: {generated_at_formatted}
"""

#: Template variables context keys
KTD_TEMPLATE_VARS = (
    "entity_name",
    "inactivity_days",
    "last_active_at_formatted",
    "generated_at_formatted",
    "approvals_required",
    "concepts",
    "decisions",
)


def _reader_date(value: Any) -> str:
    """Format a date for a reader, not as a raw ISO timestamp."""
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return text
    return f"{parsed:%B} {parsed.day}, {parsed.year}"


async def _generate_ktd_content(
    entity_name: str,
    last_active_at: Any,
    concepts: list[str] | None = None,
    decisions: list[str] | None = None,
) -> str:
    """Generate KTD content using the deterministic template (non-AI fallback).

    Falls back to the fixed template when no LLM key is configured.
    """

    now = datetime.now(UTC)
    inactivity_days = get_settings().ktd_inactivity_days
    concepts_str = ", ".join(concepts or []) or "none"
    decisions_str = ", ".join(decisions or []) or "none"
    generated_at = f"{now:%d %B %Y}, {now:%H:%M} UTC"

    return KTD_TEMPLATE.format(
        entity_name=entity_name,
        inactivity_days=inactivity_days,
        last_active_at_formatted=_reader_date(last_active_at),
        generated_at_formatted=generated_at,
        approvals_required=KTD_APPROVALS_REQUIRED,
        concepts=concepts_str,
        decisions=decisions_str,
    )
