"""Tests for Stage 2 (fastembed encapsulation).

Every test injects an embedder. Loading the real 90MB model inside a unit
test would make the suite network-dependent and slow without testing
anything `semantic_similarity` owns — the model itself is measured for real
by tests/test_entity_resolution_adversarial.py and by the warmup check.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from app.entity_resolution.stage2_semantic import (
    Embedder,
    _FastEmbedEncoder,
    cosine,
    embed_many,
    semantic_similarity,
)


def _fixed_embedder(vectors: dict[str, list[float]]) -> Embedder:
    def _embed(texts: Sequence[str]) -> list[list[float]]:
        return [vectors[text] for text in texts]

    return _embed


class TestCosine:
    def test_identical_vectors(self) -> None:
        assert cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)

    def test_orthogonal_vectors(self) -> None:
        assert cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)

    def test_opposite_vectors(self) -> None:
        assert cosine([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)

    def test_zero_vector_scores_zero(self) -> None:
        assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0

    def test_scales_invariantly(self) -> None:
        assert cosine([1.0, 1.0], [3.0, 3.0]) == pytest.approx(1.0)

    def test_length_mismatch_raises(self) -> None:
        with pytest.raises(ValueError, match="length mismatch"):
            cosine([1.0], [1.0, 2.0])


class TestSemanticSimilarity:
    def test_identical_texts_score_one(self) -> None:
        embedder = _fixed_embedder({"a": [1.0, 0.0], "b": [1.0, 0.0]})
        assert semantic_similarity("a", "b", embedder=embedder) == pytest.approx(1.0)

    def test_opposite_vectors_map_to_zero(self) -> None:
        # cosine -1 must map to 0, not stay negative: a negative term would
        # cancel real evidence in the weighted blend.
        embedder = _fixed_embedder({"a": [1.0, 0.0], "b": [-1.0, 0.0]})
        assert semantic_similarity("a", "b", embedder=embedder) == pytest.approx(0.0)

    def test_batches_both_names_in_one_call(self) -> None:
        calls: list[list[str]] = []
        vectors = {"a": [1.0, 0.0], "b": [1.0, 0.0]}

        def embed(texts: Sequence[str]) -> list[list[float]]:
            calls.append(list(texts))
            return [vectors[text] for text in texts]

        semantic_similarity("a", "b", embedder=embed)

        assert calls == [["a", "b"]]


class TestEmbedMany:
    def test_empty_input_returns_empty_without_loading_model(self) -> None:
        assert embed_many([]) == []


class TestFastEmbedEncoder:
    class _FakeFastEmbed:
        def embed(self, documents: list[str]) -> list[list[float]]:
            return [[float(index), 1.0] for index, _ in enumerate(documents)]

    def test_single_string_returns_one_vector(self) -> None:
        encoder = _FastEmbedEncoder(self._FakeFastEmbed())
        vector = encoder.encode("Priya", normalize_embeddings=True)
        assert list(vector) == [0.0, 1.0]

    def test_sequence_returns_one_vector_per_text(self) -> None:
        encoder = _FastEmbedEncoder(self._FakeFastEmbed())
        vectors = encoder.encode(["a", "b"], normalize_embeddings=True)
        assert [list(vector) for vector in vectors] == [[0.0, 1.0], [1.0, 1.0]]

    def test_empty_sequence_returns_empty(self) -> None:
        assert _FastEmbedEncoder(self._FakeFastEmbed()).encode([]) == []
