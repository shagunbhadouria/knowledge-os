"""Knowledge-gap logging must stay active for normal and production requests."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize("node_env", ["development", "production"])
async def test_requests_still_log_knowledge_gaps(
    monkeypatch: pytest.MonkeyPatch, node_env: str
) -> None:
    monkeypatch.setenv("NODE_ENV", node_env)
    from app.config import get_settings

    get_settings.cache_clear()

    import app.retrieval as retrieval_mod
    from app.graph import write_repository

    async def fake_search(question: str, top_k: int = 10) -> list[object]:
        return []

    monkeypatch.setattr(retrieval_mod, "bm25_search", fake_search)
    monkeypatch.setattr(retrieval_mod, "vector_search", fake_search)

    async def fake_enrich(fused: list[object]) -> list[object]:
        return fused

    monkeypatch.setattr(retrieval_mod, "enrich_node_properties", fake_enrich)
    monkeypatch.setattr(retrieval_mod, "filter_temporal", lambda fused, **kwargs: fused)
    monkeypatch.setattr(
        retrieval_mod, "temporal_score_adjustment", lambda fused, **kwargs: fused
    )

    create_question = AsyncMock(return_value="question-1")
    monkeypatch.setattr(write_repository, "create_question", create_question)

    await retrieval_mod.retrieve_and_fuse("What is the capital of France?")

    create_question.assert_awaited_once()
    assert create_question.await_args is not None
    kwargs = create_question.await_args.kwargs
    assert kwargs["text"] == "What is the capital of France?"
    assert kwargs["asked_by"] == "system"
    assert kwargs["source_external_id"] == "retrieval-gap"
    get_settings.cache_clear()
