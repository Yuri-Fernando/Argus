"""CI eval gate — runs the RAG evaluation suite and exits non-zero if any metric regresses below
its threshold, so a quality regression blocks merge instead of being noticed after the fact.
Closes the "eval gate no CI" item from the portfolio audit §2. Wired into
`.github/workflows/ci.yml` as a separate step from `make test` (these evals download/run a real
embedding model + a real cross-encoder model, which is slower than the rest of the unit suite and
deserves its own clearly-labeled CI step/failure rather than being buried inside `pytest -q`).

Thresholds below are set from this project's own first real measurement of each metric (see
`rag/evaluation/*_results.json`, written the same run this threshold was chosen, and the
CHANGELOG entry for the version that introduced this gate) — not an industry benchmark, not a
guess. A future regression below the *measured* number (not an aspirational one) is what this
gate catches.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from rag.evaluation.crag_eval import evaluate_crag_correction
from rag.evaluation.hybrid_rerank_eval import evaluate_hybrid_and_rerank
from rag.evaluation.precision_at_k import evaluate_precision_at_k

# Measured 2026-10-06 against this project's 24-chunk policy corpus (see CHANGELOG [2.8.0]):
#   precision@3 (dense-only)        = 1.0
#   hybrid_bm25_dense hit_rate@3    = 0.9333  (BM25-alone can regress vs. dense-only on a tiny
#                                              corpus — see hybrid_search.py's documented
#                                              `where`-filter-blindness trade-off)
#   hybrid_plus_rerank hit_rate@3   = 1.0     (reranking recovers the hybrid-alone dip)
#   CRAG correction_rate            = 1.0     (12/12 filter-mis-routed questions recovered)
# Thresholds are set at or below the measured value, not above it — a gate set exactly at the
# measured ceiling would fail on the next run's ordinary jitter (model loading, float rounding).
PRECISION_AT_K_THRESHOLD = 0.8  # pre-existing target from precision_at_k.py / ROADMAP.md Sprint 12
HYBRID_PLUS_RERANK_THRESHOLD = 0.8
CRAG_CORRECTION_RATE_THRESHOLD = 0.6


@dataclass
class GateCheck:
    name: str
    value: float
    threshold: float

    @property
    def passed(self) -> bool:
        return self.value >= self.threshold


def run_eval_gate(k: int = 3, *, write_reports: bool = False) -> tuple[bool, list[GateCheck]]:
    """Run every eval and check its headline metric against its threshold.

    Args:
        write_reports: when True, also persist each eval's full JSON report next to this module
            (same files each `rag/evaluation/*_eval.py` writes when run standalone) — used by the
            CI entrypoint so the uploaded `rag-eval-gate-results` artifact has something to show,
            without making every test of this function's logic do that I/O.

    Returns `(all_passed, checks)` so callers (the CLI entrypoint below, or a test) can inspect
    individual results instead of only a boolean.
    """
    precision_report = evaluate_precision_at_k(k=k)
    hybrid_report = evaluate_hybrid_and_rerank(k=k)
    crag_report = evaluate_crag_correction(k=k)

    if write_reports:
        out_dir = Path(__file__).resolve().parent
        (out_dir / "precision_at_k_results.json").write_text(json.dumps(precision_report, indent=2), encoding="utf-8")
        (out_dir / "hybrid_rerank_eval_results.json").write_text(json.dumps(hybrid_report, indent=2), encoding="utf-8")
        (out_dir / "crag_eval_results.json").write_text(json.dumps(crag_report, indent=2), encoding="utf-8")

    hybrid_plus_rerank_rate = next(
        s["hit_rate_at_k"] for s in hybrid_report["stages"] if s["stage"] == "hybrid_plus_rerank"
    )

    checks = [
        GateCheck("precision_at_k (dense-only)", precision_report["precision_at_k"], PRECISION_AT_K_THRESHOLD),
        GateCheck("hybrid_plus_rerank hit_rate_at_k", hybrid_plus_rerank_rate, HYBRID_PLUS_RERANK_THRESHOLD),
        GateCheck("crag correction_rate", crag_report["correction_rate"], CRAG_CORRECTION_RATE_THRESHOLD),
    ]
    return all(c.passed for c in checks), checks


def _print_and_exit() -> None:
    all_passed, checks = run_eval_gate(write_reports=True)

    print("RAG eval gate results:")
    for check in checks:
        status = "PASS" if check.passed else "FAIL"
        print(f"  [{status}] {check.name}: {check.value} (threshold >= {check.threshold})")

    if not all_passed:
        print("\nEval gate FAILED — a RAG quality metric regressed below its threshold.")
        sys.exit(1)

    print("\nEval gate PASSED.")
    sys.exit(0)


if __name__ == "__main__":
    _print_and_exit()
