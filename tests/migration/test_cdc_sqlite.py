import csv
import json
import shutil
import sqlite3

import pytest

from migration.teradata.engines.sqlite_engine import (
    FaultInjected, GapDetectedError, apply_batch, read_silver, rebuild_silver_from_bronze,
    state_hash,
)
from migration.teradata.extraction.manifest import ManifestError, discover_manifests
from migration.teradata.model import IntegrityError
from migration.teradata.pipeline import run_pipeline


def test_clean_run_passes_and_semantics(tmp_path, make_source, contract):
    r = run_pipeline(make_source(), tmp_path / "w", contract)
    assert r["reconciliation"]["passed"] and r["gold_publication_version"] == 1
    silver = read_silver(tmp_path / "w" / "argus_migration.sqlite3", contract)
    assert silver["1"]["amount"] == "999.95" and silver["1"]["commit_seq"] == "1001"
    assert silver["2"]["deleted"] == "false" and silver["2"]["status"] == "PENDING"  # re-insert 1008
    assert silver["3"]["status"] == "CANCELLED"   # mesmo event_ts: vence o maior commit_seq
    assert silver["4"]["amount"] == "1.00"        # event_ts antigo, commit posterior: vence
    assert silver["6"]["commit_seq"] == "1000"    # evento 998 anterior ao snapshot ignorado
    assert silver["7"]["deleted"] == "true"       # update + delete da mesma chave
    assert "13" in silver                          # insert


def test_replay_is_noop(tmp_path, make_source, contract):
    src = make_source()
    run_pipeline(src, tmp_path / "w", contract)
    again = run_pipeline(src, tmp_path / "w", contract)
    assert {b["status"] for b in again["batches"]} == {"replay_skipped"}
    assert again["gold_publication_version"] == 1
    assert again["reconciliation"]["passed"]


def test_counts_in_first_cdc_batch(tmp_path, make_source, contract):
    r = run_pipeline(make_source(), tmp_path / "w", contract)
    b = r["batches"][1]
    assert (b["new_events"], b["duplicate_events"], b["covered_by_snapshot"]) == (8, 1, 1)


def test_gap_fails_closed_then_late_arrival_resolves(tmp_path, make_source, contract):
    src = make_source("late")
    with pytest.raises(GapDetectedError):
        run_pipeline(src, tmp_path / "strict", contract, gap_policy="fail")
    r = run_pipeline(src, tmp_path / "rec", contract, gap_policy="record")
    ops = r["operational"]
    assert r["reconciliation"]["passed"] and not ops["open_gaps"]
    assert ops["resolved_gaps"][0]["gap_start"] == 1009
    assert ops["checkpoint"]["high_watermark"] == 1011
    # update 1009 chegou depois do delete 1010: o tombstone não é ressuscitado
    silver = read_silver(tmp_path / "rec" / "argus_migration.sqlite3", contract)
    assert silver["7"]["deleted"] == "true"


def test_open_gap_blocks_gold_publication(tmp_path, make_source, contract):
    src = make_source("late")
    assert len(discover_manifests(src)) == 4
    r = run_pipeline(src, tmp_path / "w", contract, gap_policy="record", only_batches=3)
    assert r["operational"]["open_gaps"] and not r["reconciliation"]["passed"]
    assert r["gold_publication_version"] is None
    assert r["tasks"]["publish_gold"] == "blocked_by_gate"


def test_quarantine_drift_and_remediation(tmp_path, make_source, contract):
    src = make_source("dirty")
    r = run_pipeline(src, tmp_path / "w", contract, only_batches=4)
    assert not r["reconciliation"]["passed"]      # quarentena aberta bloqueia a publicação
    assert any("quarentena" in x for x in r["reconciliation"]["gate_reasons"])
    assert r["operational"]["schema_drift"][0]["column_name"] == "channel"
    full = run_pipeline(src, tmp_path / "w", contract)   # batch 0004 corrige as 2 linhas
    assert full["reconciliation"]["passed"] and not full["operational"]["open_quarantine"]
    assert full["operational"]["quarantine_total"] == 2


def test_fault_midbatch_rolls_back_and_retry_converges(tmp_path, make_source, contract):
    src = make_source()
    manifests = discover_manifests(src)
    db = tmp_path / "w" / "argus_migration.sqlite3"
    apply_batch(db, manifests[0], contract)
    before = state_hash(read_silver(db, contract), contract)
    with pytest.raises(FaultInjected):
        apply_batch(db, manifests[1], contract, fail_after_events=3)
    assert state_hash(read_silver(db, contract), contract) == before   # rollback total
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT COUNT(*) FROM batches").fetchone()[0] == 1
        assert c.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action='batch_failed'").fetchone()[0] == 1
    assert run_pipeline(src, tmp_path / "w", contract)["reconciliation"]["passed"]


def test_tampered_file_rejected_by_manifest(tmp_path, make_source, contract):
    src = make_source()
    csv_path = discover_manifests(src)[1].parent / "part-00000.csv"
    rows = list(csv.DictReader(csv_path.open()))
    rows.append({**rows[0], "amount": "1.11"})
    with csv_path.open("w", newline="") as h:
        w = csv.DictWriter(h, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with pytest.raises(ManifestError):
        run_pipeline(src, tmp_path / "w", contract)


def test_batch_id_reuse_with_other_manifest_rejected(tmp_path, make_source, contract):
    ms = discover_manifests(make_source())
    db = tmp_path / "w" / "a.sqlite3"
    apply_batch(db, ms[0], contract)
    apply_batch(db, ms[1], contract)
    clone = tmp_path / "clone"
    shutil.copytree(ms[1].parent, clone)
    data = json.loads((clone / "_manifest.json").read_text())
    data["seq_end"] = 1999     # manifesto diferente, mesmo batch_id
    (clone / "_manifest.json").write_text(json.dumps(data))
    with pytest.raises(IntegrityError, match="manifesto diferente"):
        apply_batch(db, clone / "_manifest.json", contract)


def test_event_id_reused_with_other_payload_rejected(tmp_path, make_source, contract):
    ms = discover_manifests(make_source())
    db = tmp_path / "w" / "a.sqlite3"
    apply_batch(db, ms[0], contract)
    apply_batch(db, ms[1], contract)
    clone = tmp_path / "clone"
    shutil.copytree(ms[1].parent, clone)
    path = clone / "part-00000.csv"
    rows = list(csv.DictReader(path.open()))
    rows[0]["amount"] = "7.77"          # mesmo event_id do Bronze, payload diferente
    with path.open("w", newline="") as h:
        w = csv.DictWriter(h, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    from migration.teradata.extraction.manifest import write_manifest
    write_manifest(clone, stream=contract.name, batch_id="9999-cdc", kind="cdc", files=[path],
                   seq_start=1001, seq_end=1008)
    with pytest.raises(IntegrityError):
        apply_batch(db, clone / "_manifest.json", contract)


def test_cdc_before_snapshot_rejected(tmp_path, make_source, contract):
    ms = discover_manifests(make_source())
    with pytest.raises(IntegrityError, match="antes do snapshot"):
        apply_batch(tmp_path / "x.sqlite3", ms[1], contract)


def test_silver_rebuild_from_bronze_is_identical(tmp_path, make_source, contract):
    run_pipeline(make_source(), tmp_path / "w", contract)
    h = rebuild_silver_from_bronze(tmp_path / "w" / "argus_migration.sqlite3", contract)
    assert h["before"] == h["after"]


def test_audit_trail_covers_batches(tmp_path, make_source, contract):
    r = run_pipeline(make_source(), tmp_path / "w", contract)
    assert r["operational"]["audit_events"] >= len(r["batches"]) + 1
