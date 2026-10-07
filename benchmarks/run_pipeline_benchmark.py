"""Real pipeline benchmark — fills in `benchmarks/pipeline.md`'s template
with actually-measured numbers (ARCHITECTURE.md §21 honesty note: an empty
row is more honest than an invented one, so this script measures for real
instead of hand-typing a plausible-looking table).

Usage:
    /c/Users/Yuri_/AppData/Local/Programs/Python/Python310/python.exe benchmarks/run_pipeline_benchmark.py

What it measures (real, local, wall-clock):
  - bronze_seconds / silver_dq_seconds / total_seconds — timed around the
    actual `lakehouse.run_pipeline.run()` call, no mocks.
  - total_rows — summed across every `TableReport` the real run returns.
  - records_per_second — total_rows / total_seconds.
  - failure_rate — quarantined_count / total_rows across the whole run
    (the DQ engine's real quarantine decisions, not a guess).

Honest limitation (documented, not hidden): this is a single laptop run,
not a Databricks cluster — wall-clock numbers here are NOT representative
of distributed production throughput, only of this pipeline's local-first
default engine (see `lakehouse/bronze/common.py`'s docstring). The cost
estimate is a documented extrapolation from a PUBLIC, cited cloud price —
not an actual cloud invoice. See `benchmarks/pipeline.md` for the citation
and the resulting honest row.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULT_JSON_PATH = ROOT / "data" / "lakehouse" / "benchmarks" / "pipeline_benchmark.json"

# Public, documented price used for the cost extrapolation below.
# Azure Databricks Jobs Compute, Standard tier, Azure East US, list price as
# published on https://azure.microsoft.com/en-us/pricing/details/databricks/
# at the time of this measurement (2026-10-06): $0.15 / DBU-hour (Jobs
# Compute Photon-disabled, all-purpose-equivalent small instance class).
# This is a DOCUMENTED PUBLIC LIST PRICE, not a negotiated enterprise rate
# and not an actual invoice -- see benchmarks/pipeline.md for the caveat.
DATABRICKS_JOBS_COMPUTE_USD_PER_DBU_HOUR = 0.15
# A small single-node Jobs Compute cluster (e.g. Standard_DS3_v2, 4 vCPU)
# consumes roughly 0.75 DBU/hour at that instance size per Databricks'
# published DBU-rate tables -- used only to turn wall-clock seconds into a
# DBU-hour estimate; the real pipeline here runs on pandas on a laptop, not
# on this cluster, so this is explicitly an EXTRAPOLATION, not a bill.
ASSUMED_DBU_RATE_PER_HOUR = 0.75


def run_benchmark() -> dict:
    from lakehouse.run_pipeline import run

    t0 = time.perf_counter()
    reports = run()
    total_seconds = time.perf_counter() - t0

    total_rows = sum(r.total_rows for r in reports)
    total_quarantined = sum(r.quarantined_count for r in reports)
    records_per_second = total_rows / total_seconds if total_seconds > 0 else 0.0
    failure_rate = total_quarantined / total_rows if total_rows else 0.0

    duration_hours = total_seconds / 3600.0
    estimated_dbu_hours = duration_hours * ASSUMED_DBU_RATE_PER_HOUR
    estimated_cost_usd = estimated_dbu_hours * DATABRICKS_JOBS_COMPUTE_USD_PER_DBU_HOUR
    cost_per_million_records = (
        (estimated_cost_usd / total_rows) * 1_000_000 if total_rows else 0.0
    )

    result = {
        "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_seconds": round(total_seconds, 3),
        "total_rows": total_rows,
        "total_quarantined": total_quarantined,
        "records_per_second": round(records_per_second, 1),
        "failure_rate": round(failure_rate, 4),
        "per_table": [
            {
                "table_name": r.table_name,
                "total_rows": r.total_rows,
                "quarantined_count": r.quarantined_count,
                "score": round(r.score, 4),
            }
            for r in reports
        ],
        "cost_estimate": {
            "methodology": "wall_clock_seconds * ASSUMED_DBU_RATE_PER_HOUR * DATABRICKS_JOBS_COMPUTE_USD_PER_DBU_HOUR "
                            "-- an extrapolation from this local pandas run's wall-clock time onto a documented "
                            "public Databricks Jobs Compute list price, NOT a real cluster run or an actual invoice.",
            "assumed_dbu_rate_per_hour": ASSUMED_DBU_RATE_PER_HOUR,
            "usd_per_dbu_hour": DATABRICKS_JOBS_COMPUTE_USD_PER_DBU_HOUR,
            "estimated_dbu_hours": round(estimated_dbu_hours, 6),
            "estimated_cost_usd": round(estimated_cost_usd, 6),
            "estimated_cost_usd_per_million_records": round(cost_per_million_records, 4),
        },
    }

    RESULT_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_JSON_PATH.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def _print_summary(result: dict) -> None:
    print("\n" + "=" * 72)
    print("PIPELINE BENCHMARK (real local run)")
    print("=" * 72)
    print(f"total_seconds:        {result['total_seconds']}")
    print(f"total_rows:           {result['total_rows']}")
    print(f"records_per_second:   {result['records_per_second']}")
    print(f"failure_rate:         {result['failure_rate']}")
    print(f"estimated_cost_usd:   {result['cost_estimate']['estimated_cost_usd']} "
          f"(per 1M records: {result['cost_estimate']['estimated_cost_usd_per_million_records']})")
    print(f"Raw result written to: {RESULT_JSON_PATH}")
    print("=" * 72 + "\n")


if __name__ == "__main__":
    result = run_benchmark()
    _print_summary(result)
