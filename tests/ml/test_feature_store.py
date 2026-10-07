"""Feature store gap closure (Auditoria... §3): a real, minimal feature
store with point-in-time-correct lookups — see `ml/feature_store/store.py`
for why this specifically (not Feast's full scope) closes the real problem
named in the audit.

No mocks of the core logic: real SQLite-backed `FeatureStore`, and a real
`ml.features.rfm.build_rfm_features()` call in the integration test (not a
hand-fed DataFrame) proving the point-in-time guarantee holds for the
platform's actual feature-engineering code, not just a toy example.
"""
from __future__ import annotations

import pandas as pd
import pytest

from ml.feature_store.materialize import materialize_rfm_snapshot
from ml.feature_store.store import FeatureStore


@pytest.fixture
def store(tmp_path):
    s = FeatureStore(db_path=tmp_path / "feature_store.db")
    yield s
    s.close()


def test_register_and_get_feature_group(store):
    store.register_feature_group("customer_rfm", entity_key="master_customer_id", owner="data-science@argus")
    group = store.get_feature_group("customer_rfm")
    assert group["entity_key"] == "master_customer_id"
    assert group["owner"] == "data-science@argus"


def test_write_then_read_back_latest_value(store):
    df = pd.DataFrame({"master_customer_id": ["M1", "M2"], "monetary": [100.0, 200.0]})
    store.write_features("grp", df, entity_col="master_customer_id", feature_cols=["monetary"],
                          event_timestamp=pd.Timestamp("2026-01-01"))

    result = store.get_features("grp", ["M1", "M2"], ["monetary"], as_of=pd.Timestamp("2026-06-01"))
    result = result.set_index("entity_id")
    assert float(result.loc["M1", "monetary"]) == 100.0
    assert float(result.loc["M2", "monetary"]) == 200.0


def test_point_in_time_lookup_does_not_leak_future_values(store):
    """The core guarantee: a feature store that just returns "the latest
    row" leaks future information into a point-in-time join. This proves
    `as_of` actually bounds the lookup."""
    df_jan = pd.DataFrame({"master_customer_id": ["M1"], "monetary": [100.0]})
    df_mar = pd.DataFrame({"master_customer_id": ["M1"], "monetary": [250.0]})

    store.write_features("grp", df_jan, "master_customer_id", ["monetary"], pd.Timestamp("2026-01-01"))
    store.write_features("grp", df_mar, "master_customer_id", ["monetary"], pd.Timestamp("2026-03-01"))

    # Querying "as of" a date between the two writes must resolve to the
    # OLDER value -- not the newer one that didn't exist yet at that time.
    as_of_feb = store.get_features("grp", ["M1"], ["monetary"], as_of=pd.Timestamp("2026-02-01"))
    assert float(as_of_feb.set_index("entity_id").loc["M1", "monetary"]) == 100.0

    # Querying after both writes resolves to the newer value.
    as_of_april = store.get_features("grp", ["M1"], ["monetary"], as_of=pd.Timestamp("2026-04-01"))
    assert float(as_of_april.set_index("entity_id").loc["M1", "monetary"]) == 250.0

    # Querying before ANY write returns nothing for that entity -- never a
    # fabricated/default value.
    as_of_december = store.get_features("grp", ["M1"], ["monetary"], as_of=pd.Timestamp("2025-12-01"))
    assert as_of_december.empty or "M1" not in as_of_december.get("entity_id", pd.Series(dtype=object)).values


def test_append_only_write_does_not_overwrite_history(store):
    df_v1 = pd.DataFrame({"master_customer_id": ["M1"], "monetary": [100.0]})
    df_v2 = pd.DataFrame({"master_customer_id": ["M1"], "monetary": [999.0]})
    store.write_features("grp", df_v1, "master_customer_id", ["monetary"], pd.Timestamp("2026-01-01"))
    store.write_features("grp", df_v2, "master_customer_id", ["monetary"], pd.Timestamp("2026-01-01"))  # same ts, different value

    cur = store.conn.execute(
        "SELECT COUNT(*) AS n FROM feature_values WHERE feature_group='grp' AND entity_id='M1'"
    ).fetchone()
    assert cur["n"] == 2  # both rows kept -- append-only, never UPDATEd in place


# ---------------------------------------------------------------------------
# Integration: real ml.features.rfm.build_rfm_features computation, two
# genuinely different historical snapshots, resolved point-in-time.
# ---------------------------------------------------------------------------

@pytest.fixture
def id_map():
    return pd.DataFrame({"crm_customer_id": ["CRM1"], "master_customer_id": ["M1"]})


def _write_payment_snapshot(path, rows: list[dict]) -> None:
    pd.DataFrame(rows).to_parquet(path, index=False)


def test_materialize_two_real_rfm_snapshots_and_resolve_point_in_time(store, id_map, tmp_path):
    """`build_rfm_features` (ml/features/rfm.py) sums ALL rows present in
    whatever `payment_finance_path` it's given — it does not itself filter
    by date. The realistic way two snapshots differ is the same way the
    real Silver table differs over time: more rows have landed by the later
    run. This materializes the real RFM computation against two real,
    different Silver-shaped snapshots (P1+P2 only, then P1+P2+P3), proving
    the feature STORE resolves each `as_of` query to the snapshot that was
    actually true at that point in time -- not a hand-fed number.
    """
    early_path = tmp_path / "payment_finance_early.parquet"
    _write_payment_snapshot(early_path, [
        {"payment_id": "P1", "customer_id": "CRM1", "net_amount": 100.0, "status": "settled",
         "settled_at": pd.Timestamp("2026-01-10")},
        {"payment_id": "P2", "customer_id": "CRM1", "net_amount": 150.0, "status": "settled",
         "settled_at": pd.Timestamp("2026-02-10")},
    ])
    late_path = tmp_path / "payment_finance_late.parquet"
    _write_payment_snapshot(late_path, [
        {"payment_id": "P1", "customer_id": "CRM1", "net_amount": 100.0, "status": "settled",
         "settled_at": pd.Timestamp("2026-01-10")},
        {"payment_id": "P2", "customer_id": "CRM1", "net_amount": 150.0, "status": "settled",
         "settled_at": pd.Timestamp("2026-02-10")},
        {"payment_id": "P3", "customer_id": "CRM1", "net_amount": 300.0, "status": "settled",
         "settled_at": pd.Timestamp("2026-05-10")},
    ])

    # Snapshot A materialized as of just after the first two payments settled.
    materialize_rfm_snapshot(store, id_map, pd.Timestamp("2026-03-01"), payment_finance_path=early_path)
    # Snapshot B materialized later, once the Silver table grew to include the third payment.
    materialize_rfm_snapshot(store, id_map, pd.Timestamp("2026-06-01"), payment_finance_path=late_path)

    # As-of query between the two snapshots must resolve to snapshot A's REAL
    # computed monetary (100+150=250), not snapshot B's (100+150+300=550).
    mid_query = store.get_features("customer_rfm", ["M1"], ["monetary", "frequency"], as_of=pd.Timestamp("2026-04-01"))
    mid_row = mid_query.set_index("entity_id").loc["M1"]
    assert float(mid_row["monetary"]) == 250.0
    assert int(float(mid_row["frequency"])) == 2

    # As-of query after snapshot B resolves to the full real total (550, freq=3).
    late_query = store.get_features("customer_rfm", ["M1"], ["monetary", "frequency"], as_of=pd.Timestamp("2026-07-01"))
    late_row = late_query.set_index("entity_id").loc["M1"]
    assert float(late_row["monetary"]) == 550.0
    assert int(float(late_row["frequency"])) == 3
