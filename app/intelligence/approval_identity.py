"""Identity matching rules for approval eligibility."""

from __future__ import annotations

from collections.abc import Iterable

from app.entity_resolution.stage1_lexical import normalize_name


def approval_matches_entity(
    *,
    linked_entity: str,
    email: str,
    entity_name: str,
    aliases: Iterable[str] | None = None,
) -> bool:
    """Match only an explicit entity link or an exact full-email alias."""
    link = str(linked_entity or "").strip()
    if link and normalize_name(link) == normalize_name(entity_name):
        return True
    full_email = str(email or "").strip().lower()
    if not full_email:
        return False
    return any(
        str(alias or "").strip().lower() == full_email for alias in (aliases or [])
    )


__all__ = ["approval_matches_entity"]
