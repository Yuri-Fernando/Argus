"""Feature store — gap closure from
`Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt` §3: a real,
minimal feature store resolving point-in-time correctness (the actual
problem a feature store solves, not Feast's full scope).

Built on top of the existing `ml/features/` builders (`rfm.py`,
`engagement.py`, `support.py`) rather than replacing them — this package
adds versioned *storage* with an `event_timestamp` per feature value, and
a lookup (`get_features(..., as_of=...)`) that only ever returns the
latest value known *as of* a given point in time. Without that, training
a model on "today's" feature snapshot to predict a label observed in the
past silently leaks future information into the training set — the
textbook feature-store failure mode this closes.

Not Feast: no online/offline store split, no feature server, no Spark/
Flink streaming ingestion. SQLite-backed, consistent with
`mdm/governance/db.py` and `lakehouse/lineage/emitter.py`'s local-first
pattern.
"""
from __future__ import annotations

from ml.feature_store.store import FeatureStore, get_default_store

__all__ = ["FeatureStore", "get_default_store"]
