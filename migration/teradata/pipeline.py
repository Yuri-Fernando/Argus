"""DAG local da migração — mesmas tarefas e dependências do job em databricks/resources.

    verify_manifests -> ingest_batches (Bronze + Silver, por batch) -> build_gold_staging
        -> reconcile -> gate -> publish_gold   (bloqueado se a reconciliação reprovar)

A Gold só fica visível depois do gate. Uma falha no meio do DAG deixa a Gold publicada
anterior intacta; reexecutar o DAG converge porque cada batch é idempotente (event_id +
manifesto já commitado) e a Silver aplica guarda de sequência.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter
from typing import Any, Iterator

from .contracts import Contract
from .engines import create_engine
from .extraction.manifest import MANIFEST_NAME, discover_manifests, verify_manifest
from .reconciliation import expected_state, reconcile

TASKS = ("verify_manifests", "ingest_batches", "build_gold_staging", "reconcile", "gate",
         "publish_gold")


def run_pipeline(source_dir: Path, workdir: Path, contract: Contract, *, engine: str = "sqlite",
                 gap_policy: str | None = None, fail_after_events: int | None = None,
                 only_batches: int | None = None, engine_options: dict[str, Any] | None = None
                 ) -> dict[str, Any]:
    timings: dict[str, float] = {}
    task_status = {task: "pending" for task in TASKS}

    @contextmanager
    def timed(task: str) -> Iterator[None]:
        start = perf_counter()
        task_status[task] = "running"
        try:
            yield
        except BaseException:
            task_status[task] = "failed"
            raise
        finally:
            timings[task] = round(perf_counter() - start, 4)
        task_status[task] = "succeeded"

    manifests = discover_manifests(source_dir)
    if not manifests:
        raise FileNotFoundError(f"Nenhum {MANIFEST_NAME} encontrado em {source_dir}: sem origem "
                                "não há o que reconciliar (sucesso vazio é falha)")
    if only_batches is not None:
        manifests = manifests[:only_batches]
    with timed("verify_manifests"):
        for manifest in manifests:
            verify_manifest(manifest)

    runner = create_engine(engine, workdir, contract, **(engine_options or {}))
    try:
        batch_results = []
        with timed("ingest_batches"):
            for manifest in manifests:
                kwargs: dict[str, Any] = {"gap_policy": gap_policy}
                if fail_after_events is not None:
                    kwargs["fail_after_events"] = fail_after_events
                batch_results.append(runner.apply_batch(manifest, **kwargs))
        with timed("build_gold_staging"):
            runner.build_gold_staging()
        with timed("reconcile"):
            report = reconcile(contract, expected_state(manifests, contract),
                               runner.read_silver(), runner.read_gold(staging=True),
                               runner.operational_state())
        with timed("gate"):
            gate_passed = report["passed"]
        publication: int | None = None
        if gate_passed:
            with timed("publish_gold"):
                publication = runner.publish_gold(report)
        else:
            runner.record_gate_failure(report)
            task_status["publish_gold"] = "blocked_by_gate"
        result = {
            "engine": engine,
            "contract": {"name": contract.name, "version": contract.version},
            "manifests": [str(m.relative_to(source_dir)).replace("\\", "/") for m in manifests],
            "batches": batch_results,
            "tasks": task_status,
            "timings_seconds": timings,
            "gold_publication_version": publication,
            "operational": runner.operational_state(),
            "reconciliation": report,
        }
    finally:
        runner.close()
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "reconciliation.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return result
