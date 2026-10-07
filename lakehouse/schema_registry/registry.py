"""SQLite-backed schema version registry (same local-first pattern as
`mdm/governance/db.py`: one persistent connection, append-only history, a
"current" projection derived from it rather than mutated in place).

What this actually solves: `lakehouse/silver/common.py::enforce_schema`
used to `raise ValueError` the instant a declared column was missing from
the observed DataFrame -- which means a source dropping/renaming a column,
or a type changing under it, took the whole pipeline down instead of being
handled as a real (if unwelcome) event. This registry gives `enforce_schema`
somewhere to:

1. detect what changed, by diffing the observed dtypes against the last
   registered schema for that table;
2. record the diff as a new version + a `schema_evolution_events` row, so
   there is a queryable history of every drift ever seen;
3. let the caller decide how to degrade (default-fill a missing column,
   keep an unexpected new one, log a type change) instead of crashing.

Not Delta Lake's native schema evolution (`mergeSchema`) and not Unity
Catalog's column-level lineage -- this is the local-first, pandas-path
equivalent, consistent with the rest of this repo's "no cluster required"
default engine (see `lakehouse/bronze/common.py`'s docstring).
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = ROOT / "data" / "lakehouse" / "schema_registry.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    table_name TEXT NOT NULL,
    version INTEGER NOT NULL,
    schema_json TEXT NOT NULL,
    registered_at TEXT NOT NULL,
    UNIQUE(table_name, version)
);

CREATE TABLE IF NOT EXISTS schema_evolution_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    table_name TEXT NOT NULL,
    event_type TEXT NOT NULL,     -- 'column_added' | 'column_removed' | 'type_changed'
    column_name TEXT NOT NULL,
    old_type TEXT,
    new_type TEXT,
    from_version INTEGER,
    to_version INTEGER NOT NULL,
    detected_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class SchemaDiff:
    table_name: str
    version: int
    is_new_table: bool
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    type_changed: dict[str, tuple[str, str]] = field(default_factory=dict)

    @property
    def has_drift(self) -> bool:
        return bool(self.added or self.removed or self.type_changed)


class SchemaRegistry:
    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH):
        db_path = str(db_path)
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def _latest_version_row(self, table_name: str) -> sqlite3.Row | None:
        cur = self.conn.execute(
            "SELECT * FROM schema_versions WHERE table_name = ? ORDER BY version DESC LIMIT 1",
            (table_name,),
        )
        return cur.fetchone()

    def get_latest_schema(self, table_name: str) -> dict[str, str] | None:
        row = self._latest_version_row(table_name)
        if row is None:
            return None
        return json.loads(row["schema_json"])

    def get_history(self, table_name: str) -> list[dict]:
        cur = self.conn.execute(
            "SELECT * FROM schema_evolution_events WHERE table_name = ? ORDER BY id",
            (table_name,),
        )
        return [dict(r) for r in cur.fetchall()]

    def register_observed_schema(self, table_name: str, observed: dict[str, str]) -> SchemaDiff:
        """Diff `observed` ({column: dtype_str}) against the latest registered
        schema for `table_name`, and register a new version iff it drifted.

        First call for a table always registers version 1 with no diff
        (there is nothing to compare against yet).
        """
        latest_row = self._latest_version_row(table_name)
        now = _now()

        if latest_row is None:
            self.conn.execute(
                "INSERT INTO schema_versions (table_name, version, schema_json, registered_at) VALUES (?, ?, ?, ?)",
                (table_name, 1, json.dumps(observed, sort_keys=True), now),
            )
            self.conn.commit()
            return SchemaDiff(table_name=table_name, version=1, is_new_table=True)

        previous = json.loads(latest_row["schema_json"])
        prev_version = latest_row["version"]

        added = sorted(set(observed) - set(previous))
        removed = sorted(set(previous) - set(observed))
        type_changed = {
            col: (previous[col], observed[col])
            for col in (set(previous) & set(observed))
            if previous[col] != observed[col]
        }

        diff = SchemaDiff(
            table_name=table_name,
            version=prev_version,
            is_new_table=False,
            added=added,
            removed=removed,
            type_changed=type_changed,
        )

        if not diff.has_drift:
            return diff

        new_version = prev_version + 1
        diff.version = new_version
        self.conn.execute(
            "INSERT INTO schema_versions (table_name, version, schema_json, registered_at) VALUES (?, ?, ?, ?)",
            (table_name, new_version, json.dumps(observed, sort_keys=True), now),
        )
        for col in added:
            self._log_event(table_name, "column_added", col, None, observed[col], prev_version, new_version, now)
        for col in removed:
            self._log_event(table_name, "column_removed", col, previous[col], None, prev_version, new_version, now)
        for col, (old_t, new_t) in type_changed.items():
            self._log_event(table_name, "type_changed", col, old_t, new_t, prev_version, new_version, now)
        self.conn.commit()
        return diff

    def _log_event(
        self,
        table_name: str,
        event_type: str,
        column_name: str,
        old_type: str | None,
        new_type: str | None,
        from_version: int,
        to_version: int,
        detected_at: str,
    ) -> None:
        self.conn.execute(
            "INSERT INTO schema_evolution_events "
            "(table_name, event_type, column_name, old_type, new_type, from_version, to_version, detected_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (table_name, event_type, column_name, old_type, new_type, from_version, to_version, detected_at),
        )

    def close(self) -> None:
        self.conn.close()


_default_registry: SchemaRegistry | None = None


def get_default_registry() -> SchemaRegistry:
    """Process-wide singleton over `DEFAULT_DB_PATH` -- lets
    `enforce_schema` register drift without every Silver module threading a
    registry instance through its `build()` signature."""
    global _default_registry
    if _default_registry is None:
        _default_registry = SchemaRegistry()
    return _default_registry


def reset_default_registry() -> None:
    """Test-only escape hatch: force the next `get_default_registry()` call
    to open a fresh connection (e.g. after monkeypatching `DEFAULT_DB_PATH`)."""
    global _default_registry
    if _default_registry is not None:
        _default_registry.close()
    _default_registry = None
