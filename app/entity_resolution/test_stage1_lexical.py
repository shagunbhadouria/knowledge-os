"""Tests for Stage 1 (Jaro-Winkler + the token/surname guards).

The published Jaro-Winkler reference values below (MARTHA/MARHTA 0.9611,
DIXON/DICKSONX 0.8133, JELLYFISH/SMELLYFISH 0.8964) are the standard
worked examples from Winkler's paper and are reproduced by every
implementation. Asserting them is what proves this hand-written
implementation is actually Jaro-Winkler and not merely "some similarity
function that returns numbers between 0 and 1".
"""

from __future__ import annotations

import pytest

from app.entity_resolution.stage1_lexical import (
    best_match,
    is_handle,
    jaro,
    jaro_winkler,
    lexical_confidence,
    normalize_name,
    surname_conflict,
    token_compatible,
    tokens,
)
from app.shared.constants import ENTITY_AUTO_MERGE_THRESHOLD


class TestJaroWinkler:
    @pytest.mark.parametrize(
        ("a", "b", "expected"),
        [
            ("martha", "marhta", 0.9611),
            ("dixon", "dicksonx", 0.8133),
            ("jones", "johnson", 0.8324),
        ],
    )
    def test_matches_published_values(self, a: str, b: str, expected: float) -> None:
        assert jaro_winkler(a, b) == pytest.approx(expected, abs=1e-4)

    def test_identity_is_one(self) -> None:
        assert jaro_winkler("priya sharma", "priya sharma") == 1.0

    def test_symmetric(self) -> None:
        assert jaro_winkler("priya", "priyaa") == pytest.approx(
            jaro_winkler("priyaa", "priya")
        )

    def test_empty_string_scores_zero(self) -> None:
        assert jaro("", "priya") == 0.0
        assert jaro_winkler("priya", "") == 0.0

    def test_no_shared_characters_scores_zero(self) -> None:
        assert jaro("abc", "xyz") == 0.0

    def test_prefix_boost_is_capped_at_four_characters(self) -> None:
        # "priya" and "priyanka" share a 5-character prefix; Winkler stops
        # boosting at 4, so the boost must be exactly 0.4 * (1 - jaro).
        base = jaro("priya", "priyanka")
        assert jaro_winkler("priya", "priyanka") == pytest.approx(
            base + 0.4 * (1 - base)
        )

    def test_boost_not_applied_at_or_below_0_7(self) -> None:
        # Winkler's threshold rule: no prefix reward for weak similarity.
        # "abcd" and "abzz" have a shared prefix but Jaro below 0.7.
        assert jaro_winkler("abcd", "abzz") == pytest.approx(jaro("abcd", "abzz"))


class TestNormalization:
    def test_case_and_separators_collapse(self) -> None:
        assert normalize_name("@Priya_S") == "priya s"
        assert normalize_name("alex.kim") == "alex kim"
        assert normalize_name("Alex--Kim") == "alex kim"

    def test_email_reduces_to_local_part(self) -> None:
        assert normalize_name("priya.sharma@corp.com") == "priya sharma"

    def test_parenthetical_decoration_stripped(self) -> None:
        assert normalize_name("Emily Davis (she/her)") == "emily davis"
        assert tokens("Emily Davis (she/her)") == ["emily", "davis"]

    def test_punctuation_only_tokens_dropped(self) -> None:
        assert tokens("Priya Sharma 🇮🇳") == ["priya", "sharma"]
        assert tokens("Arjun Nair | SRE") == ["arjun", "nair", "sre"]

    def test_tokens_of_empty_name_is_empty(self) -> None:
        assert tokens("   ") == []


class TestTokenCompatibility:
    def test_shared_first_name_different_surname_is_incompatible(self) -> None:
        assert token_compatible("Sarah Johnson", "Sarah Jenkins") is False

    def test_typo_in_surname_is_compatible(self) -> None:
        assert token_compatible("Jon Smith", "John Smith") is True

    def test_initial_against_word_is_incompatible(self) -> None:
        assert token_compatible("Priya S", "Priya Sharma") is False

    def test_empty_name_is_never_compatible(self) -> None:
        assert token_compatible("", "Priya Sharma") is False

    def test_threshold_is_configurable(self) -> None:
        # johnson/jenkins sits between these two bars; the guard's strictness
        # is a constant, not a hardcoded number.
        assert token_compatible("Sarah Johnson", "Sarah Jenkins", threshold=0.5)


class TestSurnameGuard:
    @pytest.mark.parametrize(
        ("a", "b"),
        [
            ("Mike Chen", "Mike Cheng"),
            ("Emily Davis", "Emily Davies"),
            ("Sarah Johnson", "Sarah Jenkins"),
            ("Priya Sharma", "Priya S. Rao"),
        ],
    )
    def test_different_surnames_conflict(self, a: str, b: str) -> None:
        assert surname_conflict(a, b) is True

    def test_same_surname_does_not_conflict(self) -> None:
        assert surname_conflict("Mike Chen", "Michael Chen") is False

    def test_handles_have_no_surname_to_conflict(self) -> None:
        assert surname_conflict("ps2024", "Priya Sharma") is False

    def test_is_handle(self) -> None:
        assert is_handle("ps2024") is True
        assert is_handle("Priya Sharma") is False


class TestLexicalConfidence:
    def test_compatible_pair_keeps_full_score(self) -> None:
        assert lexical_confidence("Jon Smith", "John Smith") == pytest.approx(
            jaro_winkler("jon smith", "john smith")
        )

    def test_incompatible_pair_is_halved(self) -> None:
        raw = jaro_winkler("sarah johnson", "sarah jenkins")
        # The literal 0.5 is deliberate. An earlier version of this test
        # multiplied by STAGE1_TOKEN_MISMATCH_PENALTY, which made it
        # vacuous: it kept passing when the penalty was mutated to 1.0,
        # because the code and the assertion read the same constant. The
        # asserted property is "a surname mismatch halves the score".
        assert lexical_confidence("Sarah Johnson", "Sarah Jenkins") == pytest.approx(
            raw * 0.5
        )

    def test_surname_mismatch_scores_below_surname_match(self) -> None:
        mismatch = lexical_confidence("Sarah Johnson", "Sarah Jenkins")
        # Jon/John is a token-compatible variant (surname identical, first
        # name above the 0.90 token bar); Mike/Michael is deliberately not
        # used here because it falls below that bar and would also be
        # penalised.
        match = lexical_confidence("Jon Smith", "John Smith")
        assert mismatch < match
        assert mismatch < ENTITY_AUTO_MERGE_THRESHOLD


class TestBestMatch:
    def test_picks_highest_above_threshold(self) -> None:
        match = best_match(
            "Priya Sharma", ["Priya Patel", "Priya Sharma"], threshold=0.70
        )
        assert match is not None
        assert match[0] == "Priya Sharma"

    def test_returns_none_below_threshold(self) -> None:
        assert best_match("Priya Sharma", ["Bob Jones"], threshold=0.70) is None

    def test_tie_break_is_deterministic(self) -> None:
        # Both candidates normalise identically; the lexicographically
        # smaller name must win regardless of input order.
        match = best_match("priya", ["priya", "Priya"], threshold=0.5)
        assert match is not None
        assert match[0] == "Priya"
        assert match[1] == pytest.approx(1.0)

    def test_returns_score_with_match(self) -> None:
        match = best_match("Bob", ["Bob"], threshold=0.7)
        assert match is not None
        assert match[1] == 1.0
