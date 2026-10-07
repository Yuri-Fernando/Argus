"""Materializes real `ml/features/rfm.py` output into the feature store.

This is the bridge between the existing (flat, "current snapshot only")
`ml/features/build_features.py` pipeline and the new point-in-time-aware
`ml.feature_store`: every time this runs with a given `reference_date`, it
writes one versioned snapshot — call it again later with a later
`reference_date` and the store now holds two genuinely different
historical values per customer (recency/frequency/monetary all legitimately
change as more payments settle), which is exactly what
`get_features(..., as_of=...)` needs to resolve correctly.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from ml.feature_store.store import FeatureStore
from ml.features.rfm import PAYMENT_FINANCE_PATH, build_rfm_features

FEATURE_GROUP = "customer_rfm"
FEATURE_COLS = ["recency_days", "frequency", "monetary"]


def materialize_rfm_snapshot(
    store: FeatureStore,
    id_map: pd.DataFrame,
    reference_date: pd.Timestamp,
    payment_finance_path: Path = PAYMENT_FINANCE_PATH,
) -> int:
    """Computes real RFM features as of `reference_date` and writes them
    into `store` under the `customer_rfm` feature group. Returns the
    number of (entity, feature) rows written.
    """
    store.register_feature_group(
        FEATURE_GROUP,
        entity_key="master_customer_id",
        description="Recency/Frequency/Monetary features from ml/features/rfm.py",
        owner="data-science@argus",
        source_module="ml.features.rfm",
    )
    rfm_df = build_rfm_features(id_map, reference_date, payment_finance_path=payment_finance_path)
    return store.write_features(
        FEATURE_GROUP, rfm_df, entity_col="master_customer_id",
        feature_cols=FEATURE_COLS, event_timestamp=reference_date,
    )


if __name__ == "__main__":  # pragma: no cover - manual/demo entrypoint
    from ml.features.entity_map import load_customer_id_map

    store = FeatureStore()
    id_map = load_customer_id_map()
    max_settled = pd.read_parquet(PAYMENT_FINANCE_PATH, columns=["settled_at"])["settled_at"].max()
    reference_date = max_settled + pd.Timedelta(days=1)
    n = materialize_rfm_snapshot(store, id_map, reference_date)
    print(f"Materialized {n} feature rows as of {reference_date.date()}")
