"""OpenLineage-spec-shaped event emitter, persisted locally.

Event shape mirrors https://openlineage.io/docs/spec/object-model (producer/
job/run/inputs/outputs with facets) closely enough to be forwarded to a real
OpenLineage HTTP backend later (see package docstring for the honest caveat
about not depending on one today).

Persistence, same local-first pattern as `mdm/governance/db.py` and
`lakehouse/schema_registry/registry.py`: one SQLite file
(`data/lakehouse/lineage.db`) for queryability, plus an append-only JSON
Lines file (`data/lakehouse/lineage/events.jsonl`) holding the exact
OpenLineage-shaped payload for each event -- the JSONL file is what a real
OpenLineage HTTP client would have POSTed, verbatim.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = ROOT / "data" / "lakehouse" / "lineage.db"
DEFAULT_JSONL_PATH = ROOT / "data" / "lakehouse" / "lineage" / "events.jsonl"

PRODUCER = "https://github.com/synkra/argus/lakehouse/lineage"  # OpenLineage `producer` field
NAMESPACE = "argus.lakehouse"

SCHEMA = """
CREATE TABLE IF NOT EXISTS lineage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    job_name TEXT NOT NULL,
    event_type TEXT NOT NULL,   -- START | COMPLETE | FAIL (OpenLineage RunEvent.eventType)
    event_time TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
"""


@dataclass
class Dataset:
    """Mirrors OpenLineage's `Dataset` object: namespace + name + facets."""
    name: str
    namespace: str = NAMESPACE
    facets: dict = field(default_factory=dict)

    def to_openlineage(self) -> dict:
        return {"namespace": self.namespace, "name": self.name, "facets": self.facets}


def schema_facet(df_columns: list[str], dtypes: list[str]) -> dict:
    """OpenLineage `SchemaDatasetFacet`-shaped column list."""
    return {"schema": {"fields": [{"name": c, "type": t} for c, t in zip(df_columns, dtypes)]}}


def row_count_facet(n: int) -> dict:
    """Not an official OpenLineage facet name collision -- modeled after the
    community `outputStatistics`/`rowCount` convention used by
    `openlineage-dbt`/`openlineage-spark` integrations."""
    return {"outputStatistics": {"rowCount": n}}


class LineageEmitter:
    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH, jsonl_path: str | Path = DEFAULT_JSONL_PATH):
        db_path = str(db_path)
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

        self.jsonl_path = Path(jsonl_path)
        if str(jsonl_path) != ":memory:":
            self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)

    def start_run(self, job_name: str, inputs: list[Dataset] | None = None) -> str:
        run_id = str(uuid.uuid4())
        self._emit(run_id, job_name, "START", inputs=inputs or [], outputs=[])
        return run_id

    def complete_run(
        self,
        run_id: str,
        job_name: str,
        inputs: list[Dataset] | None = None,
        outputs: list[Dataset] | None = None,
    ) -> None:
        self._emit(run_id, job_name, "COMPLETE", inputs=inputs or [], outputs=outputs or [])

    def fail_run(self, run_id: str, job_name: str, error_message: str) -> None:
        self._emit(
            run_id, job_name, "FAIL", inputs=[], outputs=[],
            run_facets={"errorMessage": {"message": error_message}},
        )

    def _emit(
        self,
        run_id: str,
        job_name: str,
        event_type: str,
        inputs: list[Dataset],
        outputs: list[Dataset],
        run_facets: dict | None = None,
    ) -> None:
        event_time = datetime.now(timezone.utc).isoformat()
        payload = {
            "eventType": event_type,
            "eventTime": event_time,
            "producer": PRODUCER,
            "schemaURL": "https://openlineage.io/spec/1-0-5/OpenLineage.json#/definitions/RunEvent",
            "run": {"runId": run_id, "facets": run_facets or {}},
            "job": {"namespace": NAMESPACE, "name": job_name},
            "inputs": [d.to_openlineage() for d in inputs],
            "outputs": [d.to_openlineage() for d in outputs],
        }
        self.conn.execute(
            "INSERT INTO lineage_events (run_id, job_name, event_type, event_time, payload_json) VALUES (?, ?, ?, ?, ?)",
            (run_id, job_name, event_type, event_time, json.dumps(payload)),
        )
        self.conn.commit()
        if str(self.jsonl_path) != ":memory:":
            try:
                with open(self.jsonl_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(payload) + "\n")
            except OSError:
                pass  # JSONL mirror is best-effort; SQLite is the source of truth

    def events_for_run(self, run_id: str) -> list[dict]:
        cur = self.conn.execute(
            "SELECT * FROM lineage_events WHERE run_id = ? ORDER BY id", (run_id,)
        )
        return [dict(r) for r in cur.fetchall()]

    def events_for_job(self, job_name: str) -> list[dict]:
        cur = self.conn.execute(
            "SELECT * FROM lineage_events WHERE job_name = ? ORDER BY id", (job_name,)
        )
        return [dict(r) for r in cur.fetchall()]

    def close(self) -> None:
        self.conn.close()


_default_emitter: LineageEmitter | None = None


def get_default_emitter() -> LineageEmitter:
    global _default_emitter
    if _default_emitter is None:
        _default_emitter = LineageEmitter()
    return _default_emitter


def reset_default_emitter() -> None:
    global _default_emitter
    if _default_emitter is not None:
        _default_emitter.close()
    _default_emitter = None
