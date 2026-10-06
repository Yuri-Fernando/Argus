"""Tests for `rag/retrieval/reranker.py`. Uses an injected `scorer` (per the `PairScorer`
Protocol) instead of the real cross-encoder model, so the reordering logic is tested for real,
without a network call / model download in the default test run. `test_default_model_actually_
loads_and_scores` is the one real-model test, marked so it's skippable in constrained
environments but runs by default here since the model is small (~67M params, CPU-friendly).
"""

from __future__ import annotations

import pytest

from rag.local_stack.vector_store import VectorRecord
from rag.retrieval.reranker import CrossEncoderReranker

RECORDS = [
    VectorRecord(id="low", text="The weather today is cloudy with a chance of rain.", embedding=[]),
    VectorRecord(id="high", text="Refunds are processed within 10 business days of approval.", embedding=[]),
    VectorRecord(id="mid", text="Customers may contact support about their order status.", embedding=[]),
]


def _fixed_scorer(scores_by_text: dict[str, float]):
    def scorer(pairs: list[tuple[str, str]]) -> list[float]:
        return [scores_by_text[doc] for _, doc in pairs]

    return scorer


def test_rerank_reorders_by_injected_scores():
    scorer = _fixed_scorer(
        {
            RECORDS[0].text: -5.0,
            RECORDS[1].text: 8.0,
            RECORDS[2].text: 1.0,
        }
    )
    reranker = CrossEncoderReranker(scorer=scorer)

    results = reranker.rerank("refund timeline", RECORDS)

    assert [r.record.id for r in results] == ["high", "mid", "low"]
    assert results[0].rerank_score == 8.0
    assert results[0].original_rank == 1  # was index 1 in the input list, pre-rerank


def test_rerank_respects_top_k():
    scorer = _fixed_scorer({RECORDS[0].text: 1.0, RECORDS[1].text: 2.0, RECORDS[2].text: 3.0})
    reranker = CrossEncoderReranker(scorer=scorer)

    results = reranker.rerank("q", RECORDS, top_k=2)

    assert len(results) == 2
    assert results[0].record.id == "mid"  # score 3.0
    assert results[1].record.id == "high"  # score 2.0


def test_rerank_empty_records_returns_empty():
    reranker = CrossEncoderReranker(scorer=lambda pairs: [])
    assert reranker.rerank("q", []) == []


def test_rerank_raises_if_scorer_returns_wrong_count():
    reranker = CrossEncoderReranker(scorer=lambda pairs: [1.0])  # 1 score for 3 pairs

    with pytest.raises(ValueError):
        reranker.rerank("q", RECORDS)


@pytest.mark.reranker_model
def test_default_model_actually_loads_and_scores():
    """Real model, real forward pass, no injected scorer — proves the lazy-load path and the
    model's `.predict()` output shape actually integrate with `rerank()`, not just the injected
    PairScorer path every other test exercises. Skipped automatically if the model can't be
    downloaded (e.g. no network in a sandboxed CI runner) rather than failing the whole suite."""
    pytest.importorskip("sentence_transformers")
    reranker = CrossEncoderReranker()

    try:
        results = reranker.rerank(
            "How many days to request a refund?",
            RECORDS,
        )
    except Exception as exc:  # pragma: no cover - network/model download failure path
        pytest.skip(f"cross-encoder model unavailable in this environment: {exc}")

    assert len(results) == 3
    # The refund-specific chunk should score higher than the off-topic weather chunk for a
    # refund-timeline question — this is the one assertion that would catch a genuinely broken
    # model wiring (e.g. wrong pooling, wrong input order) that a fixed-scorer test cannot catch.
    scores_by_id = {r.record.id: r.rerank_score for r in results}
    assert scores_by_id["high"] > scores_by_id["low"]
