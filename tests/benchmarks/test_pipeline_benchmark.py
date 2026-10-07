"""Benchmark gap closure (Auditoria... §3): a real measurement of the
pipeline's throughput and a documented cost extrapolation, filling in
`benchmarks/pipeline.md`'s previously-empty template — see
`benchmarks/run_pipeline_benchmark.py` for the honesty caveats.

This runs the REAL `lakehouse.run_pipeline.run()` (same fixture pattern as
`tests/data/test_dq_quarantine.py`) and asserts on the *shape* and
*sanity* of the measured numbers, never on exact timing (timing is
inherently machine-dependent, so asserting an exact value would be a
flaky, dishonest test).
"""
from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CRM_SOURCE = REPO_ROOT / "data" / "synthetic" / "crm" / "crm_customers.csv"

pytestmark = pytest.mark.skipif(
    not CRM_SOURCE.exists(),
    reason="data/synthetic/crm/crm_customers.csv missing — run `make seed` first",
)


@pytest.fixture(scope="module")
def benchmark_result():
    from benchmarks.run_pipeline_benchmark import run_benchmark

    return run_benchmark()


def test_benchmark_measures_positive_duration_and_rows(benchmark_result):
    assert benchmark_result["total_seconds"] > 0
    assert benchmark_result["total_rows"] > 0


def test_records_per_second_is_internally_consistent(benchmark_result):
    expected = benchmark_result["total_rows"] / benchmark_result["total_seconds"]
    assert abs(benchmark_result["records_per_second"] - expected) < 1.0


def test_failure_rate_matches_real_quarantine_counts(benchmark_result):
    expected = benchmark_result["total_quarantined"] / benchmark_result["total_rows"]
    assert abs(benchmark_result["failure_rate"] - expected) < 1e-4  # result is rounded to 4 decimals
    # Real pipeline deliberately quarantines some rows (synthetic dirty
    # rates) -- a failure_rate of exactly 0 would mean the DQ wiring broke.
    assert benchmark_result["failure_rate"] > 0


def test_per_table_breakdown_covers_every_table_order_entry(benchmark_result):
    table_names = {t["table_name"] for t in benchmark_result["per_table"]}
    assert table_names == {"crm_customer", "support_ticket", "web_event", "campaign_interaction", "payment_finance"}


def test_cost_estimate_is_documented_not_fabricated(benchmark_result):
    cost = benchmark_result["cost_estimate"]
    assert cost["usd_per_dbu_hour"] == 0.15  # the cited public Databricks list price
    assert cost["estimated_cost_usd"] >= 0
    assert "methodology" in cost and "extrapolation" in cost["methodology"]


def test_result_json_written_to_disk(benchmark_result):
    from benchmarks.run_pipeline_benchmark import RESULT_JSON_PATH

    assert RESULT_JSON_PATH.exists()
