"""Identity keys used to match a signed-in user to a graph Entity."""

from __future__ import annotations

from collections.abc import Iterable

from app.entity_resolution.stage1_lexical import normalize_name


def identity_keys(values: Iterable[str]) -> set[str]:
    """Comparison keys for raw values: user id, email, name, or alias."""
    keys: set[str] = set()
    for raw in values:
        text = str(raw or "").strip()
        if not text:
            continue
        keys.add(text.lower())
        keys.add(normalize_name(text))
        if "@" in text:
            local = text.split("@", 1)[0]
            keys.add(local.lower())
            keys.add(normalize_name(local))
    keys.discard("")
    return keys


def entity_keys(entity_name: str, aliases: Iterable[str] | None = None) -> set[str]:
    """Comparison keys for one graph Entity canonical name plus aliases."""
    return identity_keys([entity_name, *(aliases or [])])


__all__ = ["entity_keys", "identity_keys"]
