"""Shared-evidence alias signals for identity resolution (A3).

Name similarity alone cannot join a GitHub login (``priya``, ``U0PRIYA``)
to a canonical name. This module extracts evidence that does not depend on
whole-string similarity:

- ``name_part_evidence``: the given-name alpha parts (``U0PRIYA`` -> ``priya``)
  overlap. Only the first token is used so a shared surname never counts.
- ``email_domain_evidence``: two email addresses share a domain and their
  local parts share a name token (``priya.sharma@corp.com`` /
  ``priya.s@corp.com``).
- Concepts come from Stage 3 (``concept_overlap_score``) and are combined
  by the resolver.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from app.entity_resolution.stage1_lexical import tokens

_ALPHA_RUN = re.compile(r"[a-z]+")
_EMAIL = re.compile(r"[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}")
_LOCAL_SPLIT = re.compile(r"[._\-+]+")
_MIN_NAME_PART_LENGTH = 3


def _alpha_parts(token: str) -> frozenset[str]:
    return frozenset(
        part for part in _ALPHA_RUN.findall(token) if len(part) >= _MIN_NAME_PART_LENGTH
    )


def given_name_parts(name: str) -> frozenset[str]:
    """Alpha parts of the first token, e.g. ``U0PRIYA`` -> ``{"priya"}``."""

    name_tokens = tokens(name)
    if not name_tokens:
        return frozenset()
    return _alpha_parts(name_tokens[0])


def name_part_evidence(a: str, b: str) -> float:
    """1.0 when the given-name parts overlap, else 0.0."""

    parts_a, parts_b = given_name_parts(a), given_name_parts(b)
    if parts_a and parts_b and parts_a & parts_b:
        return 1.0
    return 0.0


def _email_parts(name: str) -> list[tuple[frozenset[str], str]]:
    lowered = name.strip().lower()
    found: list[tuple[frozenset[str], str]] = []
    for match in _EMAIL.finditer(lowered):
        local, domain = match.group(0).split("@", 1)
        parts = frozenset(
            token
            for token in _LOCAL_SPLIT.split(local)
            if len(token) >= _MIN_NAME_PART_LENGTH
        )
        found.append((parts, domain))
    return found


def email_domain_evidence(a: str, b: str) -> float:
    """1.0 when both are emails on the same domain with a shared name part."""

    for parts_a, domain_a in _email_parts(a):
        for parts_b, domain_b in _email_parts(b):
            if domain_a != domain_b:
                continue
            if parts_a & parts_b:
                return 1.0
    return 0.0


def surface_alias_evidence(
    name: str, canonical_name: str, aliases: Iterable[str]
) -> float:
    """Best name-part/email evidence across the canonical name and aliases."""

    best = 0.0
    for surface in (canonical_name, *aliases):
        best = max(
            best,
            name_part_evidence(name, surface),
            email_domain_evidence(name, surface),
        )
    return best
