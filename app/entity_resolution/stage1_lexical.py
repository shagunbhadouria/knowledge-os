"""Stage 1 of entity resolution: Jaro-Winkler lexical similarity.

Blueprint Phase 6: "Stage 1 Jaro-Winkler, Stage 2 sentence-transformers
embedding cosine similarity, Stage 3 Neo4j graph neighborhood."

Pure functions only — no database, no model, no I/O. That is deliberate:
this is the one stage that can be exhaustively unit-tested against a fixed
corpus, so it carries the most weight in the adversarial test set.

**Why a hand-written Jaro-Winkler instead of a package.** The benchmark
target is entity-resolution latency under 500ms for all three stages
(Blueprint 1.5). Jaro-Winkler is ~40 lines of arithmetic; a dependency
would add an install to pin and audit (R-11) for no capability gain.

**Why `token_compatible` exists.** Jaro-Winkler over full names is
structurally blind to *which* part of a name differs: "Sarah Johnson" and
"Sarah Jenkins" score in the mid-0.90s because 10 of 13 characters match,
even though they are two different people. The literal Blueprint spec
("Stage 1 Jaro-Winkler") produces that score; the benchmark target (false
merge rate under 2%) says it must not be used as an auto-merge signal on
its own. `token_compatible` is the missing discriminator: every token of
the shorter name must have a near-identical partner in the longer name, so
a shared first name with a different surname is not corroboration.

Decision logged in CHANGELOG (Phase 6a): lexical confidence =
jaro_winkler x (1.0 if token_compatible else TOKEN_MISMATCH_PENALTY).
A token mismatch does not discard the candidate — it caps it in the
0.60-0.85 review band, where a human decides.
"""

from __future__ import annotations

import re

from app.shared.constants import (
    STAGE1_TOKEN_MATCH_THRESHOLD,
    STAGE1_TOKEN_MISMATCH_PENALTY,
)

# Handles ("@priya_s"), emails ("priya.s@example.com"), and the separators
# GitHub/Slack users actually use to join a first and last name
# ("alex.kim", "alex-kim", "alex_kim"). Personal names in this system
# arrive from three different sources with three different conventions, so
# normalising the separators is what makes "alex.kim" and "Alex Kim" the
# same input rather than two unrelated candidates.
_SEPARATORS = re.compile(r"[._\-\s]+")
# Parenthetical decoration only: job titles, pronouns, team labels. "Emily
# Davis (she/her)" is the same identity as "Emily Davis"; the brackets are
# presentation, not identity. Stripped before tokenisation because a
# surname is defined as the LAST token and decoration would displace it.
_PARENTHETICALS = re.compile(r"\([^)]*\)")


def normalize_name(name: str) -> str:
    """Canonical comparison form: lowercase, separators collapsed to one
    space, edge whitespace removed. "@Priya_S" and "priya s" both become
    "priya s" — that is the point, not a side effect.

    Email-shaped identities are reduced to the local part before
    comparison: the mail domain identifies the organisation, not the
    person, and keeping it would make "priya.sharma@corp.com" look 20
    characters different from "Priya Sharma" — which it is not. The
    adversarial set covers this case explicitly.
    """

    # Strip a leading "@" (Slack/GitHub handle marker) before the email
    # rule below, otherwise "@priya_sharma" would lose everything up to the
    # marker and normalise to the empty string.
    local = name.strip().lstrip("@")
    if "@" in local:
        local = local.split("@", 1)[0]
    without_brackets = _PARENTHETICALS.sub(" ", local)
    return _SEPARATORS.sub(" ", without_brackets.strip().lower()).strip()


def tokens(name: str) -> list[str]:
    """Whitespace tokens of the normalised name, punctuation/emoji dropped.

    A token with no letters or digits is decoration (an emoji, a stray
    "|"), never part of a name, and keeping it would corrupt the
    surname-is-the-last-token rule below.
    """

    return [
        token
        for token in normalize_name(name).split()
        if any(char.isalnum() for char in token)
    ]


def is_handle(name: str) -> bool:
    """A single-token identity ("ps2024", "mchen").

    Handles have no surname, so the surname-conflict guard must not fire
    on them: "ps2024" vs "Priya Sharma" has no disagreeing surname, it has
    no surname at all, and Stage 3's graph evidence is the only thing that
    can decide.
    """

    return len(tokens(name)) == 1


def surname_conflict(a: str, b: str) -> bool:
    """True when two multi-token names end in different exact surnames.

    Exact, not fuzzy, on purpose. "Chen"/"Cheng" and "Davis"/"Davies"
    score 0.96 on Jaro-Winkler — they are different people with similar
    surnames, which is precisely the false-merge family this guard exists
    for. Accepting transliteration variants here would also accept them as
    merges, and a wrong merge is far more expensive than a human review.
    """

    tokens_a, tokens_b = tokens(a), tokens(b)
    if len(tokens_a) < 2 or len(tokens_b) < 2:
        return False
    return tokens_a[-1] != tokens_b[-1]


def jaro(a: str, b: str) -> float:
    """Jaro similarity (Winkler's base metric) in [0, 1]."""

    if a == b:
        return 1.0
    if not a or not b:
        return 0.0

    # Standard matching window from the original definition. max(...)//2 - 1
    # is floored at 0 so single-character strings still match themselves.
    window = max(max(len(a), len(b)) // 2 - 1, 0)
    a_matched = [False] * len(a)
    b_matched = [False] * len(b)
    matches = 0

    for i, char in enumerate(a):
        start = max(0, i - window)
        end = min(i + window + 1, len(b))
        for j in range(start, end):
            if not b_matched[j] and b[j] == char:
                a_matched[i] = True
                b_matched[j] = True
                matches += 1
                break

    if matches == 0:
        return 0.0

    transpositions = 0
    k = 0
    for i in range(len(a)):
        if a_matched[i]:
            while not b_matched[k]:
                k += 1
            if a[i] != b[k]:
                transpositions += 1
            k += 1

    half = transpositions / 2
    return (matches / len(a) + matches / len(b) + (matches - half) / matches) / 3


def jaro_winkler(a: str, b: str) -> float:
    """Jaro-Winkler similarity: Jaro plus a boost for a shared prefix.

    p=0.1 and a 4-character cap are the values from Winkler's original
    paper and every standard implementation — not tuned here.
    """

    similarity = jaro(a, b)
    if similarity <= 0.7:
        # Winkler's own rule: the prefix reward is only applied above the
        # standard 0.7 boost threshold. Below it the two strings are not
        # similar enough for a shared prefix to mean anything.
        return similarity

    prefix = 0
    for char_a, char_b in zip(a[:4], b[:4], strict=False):
        if char_a != char_b:
            break
        prefix += 1

    return similarity + prefix * 0.1 * (1 - similarity)


def token_compatible(
    a: str, b: str, *, threshold: float = STAGE1_TOKEN_MATCH_THRESHOLD
) -> bool:
    """True when every token of the shorter name has a partner at or above
    `threshold` in the longer name.

    This is what stops a shared first name from being read as identity.
    An empty side is never compatible (there is nothing to corroborate).
    """

    tokens_a = tokens(a)
    tokens_b = tokens(b)
    if not tokens_a or not tokens_b:
        return False

    shorter, longer = (
        (tokens_a, tokens_b) if len(tokens_a) <= len(tokens_b) else (tokens_b, tokens_a)
    )
    return all(
        any(jaro_winkler(token, other) >= threshold for other in longer)
        for token in shorter
    )


def lexical_confidence(name: str, candidate: str) -> float:
    """Stage 1's output for one (incoming name, candidate) pair.

    The raw Jaro-Winkler score, halved when the names are token-incompatible
    (see module docstring). Always in [0, 1].
    """

    score = jaro_winkler(normalize_name(name), normalize_name(candidate))
    if token_compatible(name, candidate):
        return score
    return score * STAGE1_TOKEN_MISMATCH_PENALTY


def best_match(
    name: str, candidates: list[str], *, threshold: float
) -> tuple[str, float] | None:
    """Highest-scoring candidate at or above `threshold`, or None.

    Tie-breaking is deterministic (lexicographically smallest candidate) so
    the resolver cannot produce different merges for the same input
    depending on database return order.
    """

    best: tuple[str, float] | None = None
    for candidate in candidates:
        score = lexical_confidence(name, candidate)
        if score < threshold:
            continue
        if (
            best is None
            or score > best[1]
            or (score == best[1] and candidate < best[0])
        ):
            best = (candidate, score)
    return best
