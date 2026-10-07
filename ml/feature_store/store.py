"""SQLite-backed feature store with point-in-time-correct lookups.

Schema: `feature_values` is append-only (a new `(entity_id, feature_name,
event_timestamp)` row per write, never UPDATEd in place) so a later write
for an earlier `event_timestamp` cannot retroactively change what an
earlier `as_of` query would have returned -- which is exactly how a real
point-in-time join against training labels is supposed to behave.

`get_features(..., as_of=T)` resolves, per (entity, feature), the row with
the greatest `event_timestamp <= T` -- never the globally-latest row. That
is the entire point-in-time-correctness guarantee this module exists to
provide; see `tests/ml/test_feature_store.py` for the leakage test this
is checked against.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = ROOT / "data" / "ml" / "feature_store.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS feature_groups (
    name TEXT PRIMARY KEY,
    entity_key TEXT NOT NULL,
    description TEXT,
    owner TEXT,
    source_module TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feature_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feature_group TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    feature_name TEXT NOT NULL,
    feature_value TEXT,              -- stored as text; caller casts back (keeps the schema simple
                                       -- across numeric/categorical features, same trade-off as
                                       -- mdm/governance's before/after_json snapshots)
    event_timestamp TEXT NOT NULL,    -- when the feature value became true in the real world
    ingested_at TEXT NOT NULL         -- when this row was written to the store (!= event_timestamp)
);

CREATE INDEX IF NOT EXISTS idx_feature_values_lookup
    ON feature_values (feature_group, entity_id, feature_name, event_timestamp);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class FeatureStore:
    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH):
        db_path = str(db_path)
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def register_feature_group(
        self,
        name: str,
        entity_key: str,
        description: str = "",
        owner: str = "",
        source_module: str = "",
    ) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO feature_groups (name, entity_key, description, owner, source_module, created_at) "
            "VALUES (?, ?, ?, ?, ?, COALESCE((SELECT created_at FROM feature_groups WHERE name = ?), ?))",
            (name, entity_key, description, owner, source_module, name, _now()),
        )
        self.conn.commit()

    def get_feature_group(self, name: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM feature_groups WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None

    def write_features(
        self,
        feature_group: str,
        df: pd.DataFrame,
        entity_col: str,
        feature_cols: list[str],
        event_timestamp: pd.Timestamp,
    ) -> int:
        """Writes one `feature_values` row per (entity, feature) in `df` at
        `event_timestamp`. Returns the number of rows written.

        Calling this twice with the same `event_timestamp` for the same
        entity/feature appends a second row rather than overwriting -- the
        store is append-only by design (see module docstring). Callers that
        want "the current value as of now" should pass a fresh, later
        `event_timestamp` on every materialization run, exactly like
        `ml/feature_store/materialize.py` does.
        """
        ts = pd.Timestamp(event_timestamp).isoformat()
        ingested = _now()
        rows = []
        for _, row in df.iterrows():
            entity_id = str(row[entity_col])
            for feature_name in feature_cols:
                rows.append((feature_group, entity_id, feature_name, str(row[feature_name]), ts, ingested))
        self.conn.executemany(
            "INSERT INTO feature_values (feature_group, entity_id, feature_name, feature_value, event_timestamp, ingested_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        self.conn.commit()
        return len(rows)

    def get_features(
        self,
        feature_group: str,
        entity_ids: list[str],
        feature_names: list[str],
        as_of: pd.Timestamp,
    ) -> pd.DataFrame:
        """Point-in-time lookup: for each (entity, feature), returns the
        value from the row with the greatest `event_timestamp <= as_of`.
        An entity/feature with no row at or before `as_of` is simply absent
        from the result (NaN after a pivot/reindex) -- it is never
        fabricated and never resolved to a future value.
        """
        as_of_iso = pd.Timestamp(as_of).isoformat()
        placeholders_entities = ",".join("?" for _ in entity_ids)
        placeholders_features = ",".join("?" for _ in feature_names)
        query = f"""
            SELECT entity_id, feature_name, feature_value, event_timestamp
            FROM feature_values
            WHERE feature_group = ?
              AND entity_id IN ({placeholders_entities})
              AND feature_name IN ({placeholders_features})
              AND event_timestamp <= ?
        """
        rows = self.conn.execute(
            query, (feature_group, *entity_ids, *feature_names, as_of_iso)
        ).fetchall()

        if not rows:
            return pd.DataFrame(columns=["entity_id", *feature_names])

        df = pd.DataFrame([dict(r) for r in rows])
        # Keep only the row with the max event_timestamp per (entity, feature) --
        # the point-in-time resolution step.
        df = df.sort_values("event_timestamp").groupby(["entity_id", "feature_name"], as_index=False).last()
        pivoted = df.pivot(index="entity_id", columns="feature_name", values="feature_value").reset_index()
        return pivoted

    def close(self) -> None:
        self.conn.close()


_default_store: FeatureStore | None = None


def get_default_store() -> FeatureStore:
    global _default_store
    if _default_store is None:
        _default_store = FeatureStore()
    return _default_store


def reset_default_store() -> None:
    global _default_store
    if _default_store is not None:
        _default_store.close()
    _default_store = None
