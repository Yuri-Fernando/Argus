import json
import sqlite3

import pytest

from migration.teradata.engines.sqlite_engine import read_gold, read_silver
from migration.teradata.extraction.manifest import (
    ManifestError, discover_manifests, verify_manifest, write_manifest,
)
from migration.teradata.pipeline import run_pipeline
from migration.teradata.reconciliation import expected_state, reconcile


def test_manifest_detects_truncation_and_missing_file(make_source):
    src = make_source()
    ms = discover_manifests(src)
    assert [verify_manifest(m).kind for m in ms] == ["snapshot", "cdc", "cdc"]
    part = sorted((src / "snapshot").glob("part-*.csv"))[0]
    part.write_text(part.read_text()[:-20])
    with pytest.raises(ManifestError):
        verify_manifest(ms[0])
    part.unlink()
    with pytest.raises(ManifestError, match="ausente"):
        verify_manifest(ms[0])


def test_snapshot_requires_watermark(tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("a\n1\n")
    with pytest.raises(ManifestError):
        write_manifest(tmp_path, stream="s", batch_id="0", kind="snapshot", files=[f])


def _run(tmp_path, make_source, contract):
    src = make_source()
    run_pipeline(src, tmp_path / "w", contract)
    return src, tmp_path / "w" / "argus_migration.sqlite3"


def _reconcile(src, db, contract):
    return reconcile(contract, expected_state(discover_manifests(src), contract),
                     read_silver(db, contract), read_gold(db, contract))


def test_reconcile_catches_field_tampering(tmp_path, make_source, contract):
    src, db = _run(tmp_path, make_source, contract)
    with sqlite3.connect(db) as c:
        c.execute("UPDATE silver SET amount='0.00' WHERE order_id='1'")
    rep = _reconcile(src, db, contract)
    assert not rep["passed"] and rep["hash_mismatch_count"] == 1
    assert "amount" in rep["field_mismatches"][0]["columns"]


def test_reconcile_catches_missing_extra_gold_and_kpi(tmp_path, make_source, contract):
    src, db = _run(tmp_path, make_source, contract)
    with sqlite3.connect(db) as c:
        c.execute("DELETE FROM silver WHERE order_id='5'")
        c.execute("INSERT INTO silver SELECT '99',customer_id,customer_email,region,amount,status,"
                  "event_ts,commit_seq,'X99',deleted FROM silver WHERE order_id='8'")
        c.execute("UPDATE gold SET revenue='0.00' WHERE region='SP'")
    rep = _reconcile(src, db, contract)
    assert rep["missing_count"] == 1 and rep["extra_count"] == 1
    assert not rep["gold"]["passed"] and not rep["kpis_passed"] and not rep["checksum_match"]


def test_swapped_values_caught_where_counts_would_not(tmp_path, make_source, contract):
    src, db = _run(tmp_path, make_source, contract)
    with sqlite3.connect(db) as c:   # troca valores entre duas linhas: soma e contagem iguais
        a = c.execute("SELECT amount FROM silver WHERE order_id='8'").fetchone()[0]
        b = c.execute("SELECT amount FROM silver WHERE order_id='9'").fetchone()[0]
        c.execute("UPDATE silver SET amount=? WHERE order_id='8'", (b,))
        c.execute("UPDATE silver SET amount=? WHERE order_id='9'", (a,))
    rep = _reconcile(src, db, contract)
    assert rep["target"]["kpis"]["total_revenue"] == rep["source"]["kpis"]["total_revenue"]
    assert not rep["passed"] and rep["hash_mismatch_count"] == 2


def test_gate_failure_keeps_previous_gold(tmp_path, make_source, contract):
    src, db = _run(tmp_path, make_source, contract)
    gold_before = read_gold(db, contract)
    with sqlite3.connect(db) as c:
        c.execute("UPDATE silver SET status='SHIPPED' WHERE order_id='8'")   # corrompe a Silver
    r = run_pipeline(src, tmp_path / "w", contract)
    assert not r["reconciliation"]["passed"] and r["tasks"]["publish_gold"] == "blocked_by_gate"
    assert read_gold(db, contract) == gold_before
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT COUNT(*) FROM audit_log WHERE "
                         "action='gold_publication_blocked'").fetchone()[0] == 1
    saved = json.loads((tmp_path / "w" / "reconciliation.json").read_text())
    assert saved["gold_publication_version"] is None


def test_larger_volume_reconciles(tmp_path, make_source, contract):
    src = make_source(rows=2000, bulk_updates=1500, partitions=4)
    r = run_pipeline(src, tmp_path / "w", contract)
    assert r["reconciliation"]["passed"] and r["reconciliation"]["source"]["keys"] == 2001
