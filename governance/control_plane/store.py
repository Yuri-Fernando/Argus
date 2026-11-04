"""Persistência local do control plane: um único arquivo SQLite (local-first).

SQLite não é um armazenamento imutável: a integridade do histórico de auditoria vem do hash
encadeado em ``audit.py`` (detecta adulteração, não a impede).
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, correlation_id TEXT NOT NULL, actor TEXT NOT NULL,
    action TEXT NOT NULL, resource TEXT NOT NULL, outcome TEXT NOT NULL,
    detail_json TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_assets (
    asset_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS access_requests (
    request_id TEXT PRIMARY KEY, requester TEXT NOT NULL, asset_id TEXT NOT NULL,
    action TEXT NOT NULL, justification TEXT NOT NULL, requested_days INTEGER NOT NULL,
    status TEXT NOT NULL, created_at TEXT NOT NULL, decided_by TEXT, decided_at TEXT,
    decision_note TEXT
);
CREATE TABLE IF NOT EXISTS access_grants (
    grant_id TEXT PRIMARY KEY, request_id TEXT NOT NULL, principal_id TEXT NOT NULL,
    asset_id TEXT NOT NULL, action TEXT NOT NULL, granted_by TEXT NOT NULL,
    granted_at TEXT NOT NULL, expires_at TEXT NOT NULL, status TEXT NOT NULL,
    revoked_at TEXT, revoked_by TEXT, revoke_reason TEXT, last_used_at TEXT,
    last_reviewed_at TEXT
);
CREATE TABLE IF NOT EXISTS quality_observations (
    obs_id INTEGER PRIMARY KEY AUTOINCREMENT, dataset TEXT NOT NULL, rule TEXT NOT NULL,
    observed_at TEXT NOT NULL, passed INTEGER NOT NULL, value TEXT, threshold TEXT,
    severity TEXT NOT NULL, evidence_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS incidents (
    incident_id TEXT PRIMARY KEY, dataset TEXT NOT NULL, rule TEXT NOT NULL,
    severity TEXT NOT NULL, status TEXT NOT NULL, detected_at TEXT NOT NULL,
    assignee TEXT, owner TEXT, steward TEXT, evidence_json TEXT NOT NULL,
    impact_json TEXT NOT NULL, corrective_action TEXT, resolved_at TEXT, closed_at TEXT,
    reopen_count INTEGER NOT NULL DEFAULT 0, escalated INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS incident_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL, ts TEXT NOT NULL,
    actor TEXT NOT NULL, from_status TEXT, to_status TEXT NOT NULL, note TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, system_id TEXT NOT NULL, status TEXT NOT NULL,
    decided_by TEXT NOT NULL, decided_at TEXT NOT NULL, note TEXT NOT NULL
);
"""


class ControlPlaneDB:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "ControlPlaneDB":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
