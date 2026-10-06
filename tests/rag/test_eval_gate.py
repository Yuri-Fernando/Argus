"""Tests for `rag/evaluation/eval_gate.py`'s threshold/aggregation logic.

The three underlying `evaluate_*` functions are monkeypatched here (they each do a real
embedding-model load + a real Chroma ingestion + — for the hybrid/crag ones — a real
cross-encoder load, which is exactly the slow, network-touching work `rag/evaluation/*_eval.py`'s
own test-adjacent real-model tests already cover). What's being tested here is `eval_gate.py`'s
own logic: does it correctly read each report's headline metric, compare against its threshold,
and fail the whole gate if any one metric is below threshold — that logic has nothing to do with
retrieval quality itself and should not need a live model to verify.
"""

from __future__ import annotations

import rag.evaluation.eval_gate as eval_gate


def _patch_evals(monkeypatch, *, precision: float, hybrid_plus_rerank: float, correction_rate: float):
    monkeypatch.setattr(eval_gate, "evaluate_precision_at_k", lambda k=3: {"precision_at_k": precision})
    monkeypatch.setattr(
        eval_gate,
        "evaluate_hybrid_and_rerank",
        lambda k=3: {
            "stages": [
                {"stage": "dense_only", "hit_rate_at_k": 1.0},
                {"stage": "hybrid_bm25_dense", "hit_rate_at_k": 0.9},
                {"stage": "hybrid_plus_rerank", "hit_rate_at_k": hybrid_plus_rerank},
            ]
        },
    )
    monkeypatch.setattr(
        eval_gate, "evaluate_crag_correction", lambda k=3: {"correction_rate": correction_rate}
    )


def test_gate_passes_when_every_metric_clears_its_threshold(monkeypatch):
    _patch_evals(monkeypatch, precision=1.0, hybrid_plus_rerank=1.0, correction_rate=1.0)

    passed, checks = eval_gate.run_eval_gate()

    assert passed is True
    assert all(c.passed for c in checks)
    assert len(checks) == 3


def test_gate_fails_when_precision_at_k_regresses(monkeypatch):
    _patch_evals(monkeypatch, precision=0.5, hybrid_plus_rerank=1.0, correction_rate=1.0)

    passed, checks = eval_gate.run_eval_gate()

    assert passed is False
    failing = [c for c in checks if not c.passed]
    assert len(failing) == 1
    assert failing[0].name.startswith("precision_at_k")


def test_gate_fails_when_hybrid_plus_rerank_regresses(monkeypatch):
    _patch_evals(monkeypatch, precision=1.0, hybrid_plus_rerank=0.2, correction_rate=1.0)

    passed, checks = eval_gate.run_eval_gate()

    assert passed is False
    assert any(not c.passed and "hybrid_plus_rerank" in c.name for c in checks)


def test_gate_fails_when_crag_correction_rate_regresses(monkeypatch):
    _patch_evals(monkeypatch, precision=1.0, hybrid_plus_rerank=1.0, correction_rate=0.0)

    passed, checks = eval_gate.run_eval_gate()

    assert passed is False
    assert any(not c.passed and "crag" in c.name for c in checks)


def test_gate_check_passed_is_a_simple_threshold_comparison():
    check = eval_gate.GateCheck(name="x", value=0.8, threshold=0.8)
    assert check.passed is True  # >=, not strictly >

    check = eval_gate.GateCheck(name="x", value=0.79, threshold=0.8)
    assert check.passed is False
