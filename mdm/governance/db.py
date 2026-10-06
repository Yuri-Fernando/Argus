"""Shared SQLite store for `mdm/governance/` (ADR pattern mirrors
`services/inference-service/src/inference_service/infrastructure/outbox.py`:
local SQLite file, one persistent connection, `check_same_thread=False`).

Default location: `data/mdm/governance.db` (already covered by the
`data/mdm/` entry in `.gitignore` -- same treatment as the pipeline's own
`data/mdm/*.parquet` outputs: real local state, not committed).

Every table that represents *current* state (`stewardship_current`,
`review_queue`, `golden_records`, `cluster_members`) is paired with an
append-only history/log table so no mutation ever destroys the record of
what it replaced -- that's what makes `merge_ops.unmerge()` a real
reconstruction rather than best-effort undo, and what makes
`lineage_events` a genuine audit trail rather than a log line.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = ROOT / "data" / "mdm" / "governance.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS stewardship_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL,
    attribute TEXT NOT NULL,
    steward TEXT NOT NULL,
    assigned_by TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    reason TEXT,
    is_current INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS review_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    id_1 TEXT NOT NULL,
    id_2 TEXT NOT NULL,
    match_probability REAL NOT NULL,
    tier TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by TEXT,
    decision_reason TEXT
);

CREATE TABLE IF NOT EXISTS golden_records (
    master_customer_id TEXT PRIMARY KEY,
    canonical_name TEXT,
    canonical_email TEXT,
    canonical_phone TEXT,
    city TEXT,
    state TEXT,
    match_confidence REAL,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS cluster_members (
    master_customer_id TEXT NOT NULL,
    crm_customer_id TEXT NOT NULL,
    PRIMARY KEY (master_customer_id, crm_customer_id)
);

CREATE TABLE IF NOT EXISTS merge_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operation TEXT NOT NULL,          -- 'merge' | 'unmerge'
    master_id_a TEXT NOT NULL,
    master_id_b TEXT,                 -- NULL for an 'unmerge' event
    before_json TEXT NOT NULL,        -- full snapshot of affected rows pre-operation
    after_json TEXT NOT NULL,         -- full snapshot of affected rows post-operation
    actor TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL,
    reverted INTEGER NOT NULL DEFAULT 0,
    reverses_event_id INTEGER
);

CREATE TABLE IF NOT EXISTS golden_record_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    master_customer_id TEXT NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    cause_type TEXT NOT NULL,         -- 'merge' | 'unmerge' | 'remediation' | 'seed'
    cause_id TEXT,
    actor TEXT,
    changed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS remediation_cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    master_customer_id TEXT NOT NULL,
    field TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',  -- 'open' | 'applied' | 'closed'
    opened_by TEXT NOT NULL,
    opened_at TEXT NOT NULL,
    correction_value TEXT,
    applied_by TEXT,
    applied_at TEXT
);

CREATE TABLE IF NOT EXISTS lineage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    actor TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    details_json TEXT
);
"""


def connect(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open (creating if needed) the governance SQLite store.

    Pass `":memory:"` for tests that want a clean, fast, disposable store.
    """
    db_path = str(db_path)
    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def log_lineage(
    conn: sqlite3.Connection,
    *,
    entity_type: str,
    entity_id: str,
    operation: str,
    actor: str,
    occurred_at: str,
    details_json: str | None = None,
) -> int:
    """Append one row to `lineage_events`. Called by every mutating function
    in this package so "who changed what, when, via which operation" is
    always answerable without inferring it from other tables after the
    fact."""
    cur = conn.execute(
        "INSERT INTO lineage_events (entity_type, entity_id, operation, actor, occurred_at, details_json) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (entity_type, entity_id, operation, actor, occurred_at, details_json),
    )
    conn.commit()
    return int(cur.lastrowid)
