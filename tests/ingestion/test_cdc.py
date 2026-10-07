"""CDC gap closure (Auditoria... §3 / IMPROVEMENTS_AND_RESEARCH.md backlog
#7): real incremental change capture via snapshot diffing over the CRM
source shape — see `ingestion/cdc/capture.py` for the documented scope
(snapshot-diff, not log-based/Debezium).

No mocks of the core logic: real pandas DataFrames, real parquet
snapshot/changelog files under a tmp_path, real diff logic.
"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from ingestion.cdc.capture import CDCCapture, ChangeOp


def _crm_df(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


@pytest.fixture
def cdc(tmp_path):
    return CDCCapture(source_name="crm_customers", key_column="crm_customer_id", cdc_root=tmp_path)


def test_initial_load_is_all_inserts(cdc):
    df = _crm_df([
        {"crm_customer_id": "C1", "name": "Ana", "email": "ana@x.com"},
        {"crm_customer_id": "C2", "name": "Bo", "email": "bo@x.com"},
        {"crm_customer_id": "C3", "name": "Caio", "email": "caio@x.com"},
    ])
    changelog = cdc.capture(df)

    assert len(changelog) == 3
    assert set(changelog["_cdc_op"]) == {ChangeOp.INSERT.value}
    assert sorted(changelog["_cdc_sequence"]) == [1, 2, 3]
    assert cdc.snapshot_path.exists()
    assert cdc.changelog_path.exists()


def test_second_capture_detects_update_delete_insert_and_leaves_unchanged_row_alone(cdc):
    df_v1 = _crm_df([
        {"crm_customer_id": "C1", "name": "Ana", "email": "ana@x.com"},
        {"crm_customer_id": "C2", "name": "Bo", "email": "bo@x.com"},
        {"crm_customer_id": "C3", "name": "Caio", "email": "caio@x.com"},
    ])
    cdc.capture(df_v1)

    df_v2 = _crm_df([
        {"crm_customer_id": "C1", "name": "Ana", "email": "ana@x.com"},             # unchanged
        {"crm_customer_id": "C2", "name": "Bo", "email": "bo.new@x.com"},            # updated
        # C3 removed -> delete
        {"crm_customer_id": "C4", "name": "Dani", "email": "dani@x.com"},            # new -> insert
    ])
    changelog = cdc.capture(df_v2)

    ops_by_key = dict(zip(changelog["crm_customer_id"], changelog["_cdc_op"]))
    assert ops_by_key == {"C2": ChangeOp.UPDATE.value, "C3": ChangeOp.DELETE.value, "C4": ChangeOp.INSERT.value}
    # C1 produced NO changelog entry at all -- proves this is real incremental
    # detection, not a full diff dump of every row every run.
    assert "C1" not in changelog["crm_customer_id"].values

    update_row = changelog[changelog["crm_customer_id"] == "C2"].iloc[0]
    before = json.loads(update_row["_before_json"])
    after = json.loads(update_row["_after_json"])
    assert before["email"] == "bo@x.com"
    assert after["email"] == "bo.new@x.com"
    changed_fields = json.loads(update_row["_changed_fields_json"])
    assert list(changed_fields.keys()) == ["email"]  # only the field that actually changed

    delete_row = changelog[changelog["crm_customer_id"] == "C3"].iloc[0]
    assert json.loads(delete_row["_before_json"])["name"] == "Caio"
    assert delete_row["_after_json"] is None

    insert_row = changelog[changelog["crm_customer_id"] == "C4"].iloc[0]
    assert json.loads(insert_row["_after_json"])["name"] == "Dani"
    assert insert_row["_before_json"] is None

    # Sequence keeps incrementing across runs rather than resetting.
    assert set(changelog["_cdc_sequence"]) == {4, 5, 6}


def test_capturing_identical_state_twice_produces_zero_new_changelog_rows(cdc):
    df = _crm_df([{"crm_customer_id": "C1", "name": "Ana", "email": "ana@x.com"}])
    cdc.capture(df)
    second_changelog = cdc.capture(df.copy())  # no change at all
    assert second_changelog.empty


def test_full_changelog_accumulates_across_runs_without_losing_history(cdc):
    cdc.capture(_crm_df([{"crm_customer_id": "C1", "name": "Ana", "email": "ana@x.com"}]))
    cdc.capture(_crm_df([{"crm_customer_id": "C1", "name": "Ana", "email": "ana2@x.com"}]))
    cdc.capture(_crm_df([{"crm_customer_id": "C1", "name": "Ana", "email": "ana3@x.com"}]))

    full_log = cdc.read_full_changelog()
    assert len(full_log) == 3  # 1 insert + 2 updates, all kept
    assert list(full_log["_cdc_op"]) == [ChangeOp.INSERT.value, ChangeOp.UPDATE.value, ChangeOp.UPDATE.value]
