"""Benchmark REAL (medido) do pipeline de migração em dados SINTÉTICOS.

Mede tempo por etapa do DAG e throughput por engine. NÃO representa Teradata, TPT, cluster
Databricks nem volume empresarial: roda em uma máquina local (ou container) com Spark em
``local[N]``. Os números só valem para esta máquina/versões registradas no JSON.

Uso: python -m benchmarks.run_migration_benchmark --rows 2000 20000 --engines sqlite delta
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

from migration.teradata.contracts import DEFAULT_CONTRACT, load_contract
from migration.teradata.pipeline import run_pipeline
from migration.teradata.seed import generate

OUT = Path(__file__).parent / "teradata_migration_results.json"


def _env() -> dict[str, object]:
    info: dict[str, object] = {"python": platform.python_version(), "platform": platform.platform(),
                               "cpu_count": os.cpu_count()}
    try:
        import pyspark
        info["pyspark"] = pyspark.__version__
        import importlib.metadata as md
        info["delta_spark"] = md.version("delta-spark")
    except Exception:  # noqa: BLE001 - ambiente sem Spark
        pass
    return info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, nargs="+", default=[2000, 20000])
    ap.add_argument("--engines", nargs="+", default=["sqlite"], choices=["sqlite", "delta"])
    ap.add_argument("--update-ratio", type=float, default=0.5, help="CDC bulk updates / rows")
    ap.add_argument("--partitions", type=int, default=4)
    args = ap.parse_args()
    contract = load_contract(DEFAULT_CONTRACT)
    spark = None
    if "delta" in args.engines:
        from migration.teradata.engines.spark_engine import create_spark
        spark = create_spark("ArgusMigrationBenchmark")
    results = []
    root = Path(tempfile.mkdtemp(prefix="argus_bench_"))
    try:
        for rows in args.rows:
            src = root / f"src_{rows}"
            started = perf_counter()
            generate(src, contract, rows=rows, bulk_updates=int(rows * args.update_ratio),
                     partitions=args.partitions)
            gen_s = perf_counter() - started
            events = rows + 8 + int(rows * args.update_ratio) + 3
            for engine in args.engines:
                options = {"spark": spark} if engine == "delta" else None
                t0 = perf_counter()
                run = run_pipeline(src, root / f"w_{rows}_{engine}", contract, engine=engine,
                                   engine_options=options)
                total = perf_counter() - t0
                results.append({
                    "rows": rows, "approx_events": events, "engine": engine,
                    "generate_seconds": round(gen_s, 3), "pipeline_seconds": round(total, 3),
                    "events_per_second": round(events / total, 1),
                    "task_seconds": run["timings_seconds"],
                    "reconciliation_passed": run["reconciliation"]["passed"],
                })
                print(json.dumps(results[-1]))
    finally:
        if spark is not None:
            spark.stop()
        shutil.rmtree(root, ignore_errors=True)
    OUT.write_text(json.dumps({
        "measured_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "environment": _env(), "synthetic": True,
        "disclaimer": "Dados sintéticos, máquina única, sem Teradata/Databricks. Não é benchmark "
                      "empresarial nem comparação de custo.",
        "results": results}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0 if all(r["reconciliation_passed"] for r in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
