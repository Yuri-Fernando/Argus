"""Integração real Spark + Delta. Roda na imagem migration/docker (RUN_DELTA_TESTS=1).

Exige a mesma semântica do engine SQLite, com paridade de checksum e de hash de estado.
"""
import os

import pytest

pytestmark = [pytest.mark.spark,
              pytest.mark.skipif(os.getenv("RUN_DELTA_TESTS") != "1",
                                 reason="requer JVM + Spark/Delta (make migration-spark-test)")]


@pytest.fixture(scope="module")
def spark():
    pytest.importorskip("delta")
    from migration.teradata.engines.spark_engine import create_spark
    s = create_spark()
    yield s
    s.stop()


def _delta(src, workdir, contract, spark, gap=None):
    from migration.teradata.pipeline import run_pipeline
    return run_pipeline(src, workdir, contract, engine="delta", gap_policy=gap,
                        engine_options={"spark": spark})


@pytest.mark.parametrize("scenario,gap", [("clean", None), ("late", "record"), ("dirty", None)])
def test_parity_with_sqlite(tmp_path, make_source, contract, spark, scenario, gap):
    from migration.teradata.engines.spark_engine import SparkEngine
    from migration.teradata.engines.sqlite_engine import SqliteEngine, state_hash
    from migration.teradata.pipeline import run_pipeline
    src = make_source(scenario)
    d = _delta(src, tmp_path / "d", contract, spark, gap)
    s = run_pipeline(src, tmp_path / "s", contract, engine="sqlite", gap_policy=gap)
    assert d["reconciliation"]["passed"] and s["reconciliation"]["passed"]
    assert d["reconciliation"]["target"]["checksum"] == s["reconciliation"]["target"]["checksum"]
    for a, b in zip(d["batches"], s["batches"]):
        for k in ("new_events", "duplicate_events", "covered_by_snapshot", "quarantined", "gaps",
                  "checkpoint_after"):
            assert a[k] == b[k], (scenario, a["batch_id"], k)
    sh = state_hash(SparkEngine(tmp_path / "d", contract, spark=spark).read_silver(), contract)
    assert sh == state_hash(SqliteEngine(tmp_path / "s", contract).read_silver(), contract)


def test_replay_idempotent_and_gold_versioned(tmp_path, make_source, contract, spark):
    src = make_source()
    _delta(src, tmp_path / "w", contract, spark)
    again = _delta(src, tmp_path / "w", contract, spark)
    assert {b["status"] for b in again["batches"]} == {"replay_skipped"}
    assert again["gold_publication_version"] == 1


def test_fault_after_silver_then_retry_converges(tmp_path, make_source, contract, spark):
    from migration.teradata.engines.spark_engine import SparkEngine
    from migration.teradata.engines.sqlite_engine import FaultInjected
    from migration.teradata.extraction.manifest import discover_manifests
    src = make_source()
    ms = discover_manifests(src)
    eng = SparkEngine(tmp_path / "w", contract, spark=spark)
    eng.apply_batch(ms[0])
    eng.fail_at = "after_silver"
    with pytest.raises(FaultInjected):
        eng.apply_batch(ms[1])
    assert "0001-cdc" not in eng.operational_state()["batches"]   # sem marcador de commit
    assert _delta(src, tmp_path / "w", contract, spark)["reconciliation"]["passed"]


def test_corruption_blocks_gold(tmp_path, make_source, contract, spark):
    from delta.tables import DeltaTable
    src = make_source()
    _delta(src, tmp_path / "w", contract, spark)
    DeltaTable.forPath(spark, str(tmp_path / "w") + "/delta/silver").update(
        "order_id = '8'", {"status": "'LOST'"})
    r = _delta(src, tmp_path / "w", contract, spark)
    assert not r["reconciliation"]["passed"] and r["tasks"]["publish_gold"] == "blocked_by_gate"


def test_contract_violations_quarantined_by_spark(tmp_path, make_source, contract, spark):
    r = _delta(make_source("dirty"), tmp_path / "w", contract, spark)
    assert r["operational"]["quarantine_total"] == 2 and not r["operational"]["open_quarantine"]
    assert r["reconciliation"]["passed"]


def test_explain_plans_available(tmp_path, make_source, contract, spark):
    from migration.teradata.engines.spark_engine import SparkEngine
    _delta(make_source(), tmp_path / "w", contract, spark)
    plans = SparkEngine(tmp_path / "w", contract, spark=spark).explain()
    assert "HashAggregate" in plans["gold_aggregate"]
