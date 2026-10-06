"""Real, reversible merge/unmerge over golden records.

Operates on the governance layer's own `golden_records` / `cluster_members`
tables (`mdm/governance/db.py`), seeded from the Entity Resolution
pipeline's real output (`data/mdm/golden_record.parquet` +
`data/mdm/clusters.parquet`, see `seed_from_pipeline()`) -- the pipeline's
own parquet outputs stay untouched, this is an additive governance layer
on top.

**Why "real and reversible" needs a stored snapshot, not an in-memory
undo:** a Python-level undo stack dies with the process. `merge()` writes
a full before/after JSON snapshot of every row it touches into
`merge_events` *in the same operation*, so `unmerge()` can reconstruct
the exact prior state from durable history at any later time -- even in a
different process -- rather than "best-effort reversing what we remember
doing".

Field merge rule when combining two golden records: the same tie-break
`mdm/survivorship/rules.py` already uses for its single-source fallback
-- most-recently-updated record wins per field, preferring a non-null
value (see that module's `_most_recently_updated`). This governance layer
doesn't have the raw per-source customer rows (it only sees already-built
golden records), so it re-applies that same *golden-record-level*
tie-break rather than re-deriving survivorship from scratch.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from mdm.governance.db import log_lineage

ROOT = Path(__file__).resolve().parents[2]
GOLDEN_RECORD_PARQUET = ROOT / "data" / "mdm" / "golden_record.parquet"
CLUSTERS_PARQUET = ROOT / "data" / "mdm" / "clusters.parquet"

GOLDEN_RECORD_FIELDS = ["canonical_name", "canonical_email", "canonical_phone", "city", "state"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class GoldenRecord:
    master_customer_id: str
    canonical_name: str | None
    canonical_email: str | None
    canonical_phone: str | None
    city: str | None
    state: str | None
    match_confidence: float | None
    created_at: str | None
    updated_at: str | None

    def as_dict(self) -> dict:
        return {
            "master_customer_id": self.master_customer_id,
            "canonical_name": self.canonical_name,
            "canonical_email": self.canonical_email,
            "canonical_phone": self.canonical_phone,
            "city": self.city,
            "state": self.state,
            "match_confidence": self.match_confidence,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def _row_to_record(row: sqlite3.Row) -> GoldenRecord:
    return GoldenRecord(**{k: row[k] for k in GoldenRecord.__dataclass_fields__})


def get_golden_record(conn: sqlite3.Connection, master_customer_id: str) -> GoldenRecord | None:
    row = conn.execute(
        "SELECT * FROM golden_records WHERE master_customer_id = ?", (master_customer_id,)
    ).fetchone()
    return _row_to_record(row) if row else None


def get_members(conn: sqlite3.Connection, master_customer_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT crm_customer_id FROM cluster_members WHERE master_customer_id = ? ORDER BY crm_customer_id",
        (master_customer_id,),
    ).fetchall()
    return [r["crm_customer_id"] for r in rows]


def upsert_golden_record(
    conn: sqlite3.Connection,
    *,
    master_customer_id: str,
    members: list[str],
    canonical_name: str | None = None,
    canonical_email: str | None = None,
    canonical_phone: str | None = None,
    city: str | None = None,
    state: str | None = None,
    match_confidence: float | None = None,
    created_at: str | None = None,
    updated_at: str | None = None,
) -> GoldenRecord:
    """Insert or fully replace one golden record and its member list.

    Used both by `seed_from_pipeline()` and directly by tests that want a
    minimal fixture without loading parquet files.
    """
    now = updated_at or _now()
    conn.execute(
        "INSERT INTO golden_records (master_customer_id, canonical_name, canonical_email, canonical_phone, "
        "city, state, match_confidence, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(master_customer_id) DO UPDATE SET "
        "canonical_name=excluded.canonical_name, canonical_email=excluded.canonical_email, "
        "canonical_phone=excluded.canonical_phone, city=excluded.city, state=excluded.state, "
        "match_confidence=excluded.match_confidence, created_at=excluded.created_at, updated_at=excluded.updated_at",
        (
            master_customer_id, canonical_name, canonical_email, canonical_phone,
            city, state, match_confidence, created_at or now, now,
        ),
    )
    conn.execute("DELETE FROM cluster_members WHERE master_customer_id = ?", (master_customer_id,))
    conn.executemany(
        "INSERT OR IGNORE INTO cluster_members (master_customer_id, crm_customer_id) VALUES (?, ?)",
        [(master_customer_id, m) for m in members],
    )
    conn.commit()
    return get_golden_record(conn, master_customer_id)  # type: ignore[return-value]


def seed_from_pipeline(
    conn: sqlite3.Connection,
    *,
    golden_record_parquet: Path = GOLDEN_RECORD_PARQUET,
    clusters_parquet: Path = CLUSTERS_PARQUET,
) -> int:
    """Load the real pipeline's `golden_record.parquet` + `clusters.parquet`
    (produced by `make mdm` / `mdm/entity_resolution/run.py::run()`) into
    this governance layer's tables. Returns the number of golden records
    seeded. Idempotent (re-running replaces rows via `upsert_golden_record`).

    Requires `pandas` + an existing pipeline run; not used by unit tests
    (which build small fixtures directly via `upsert_golden_record`), only
    by integration/demo code.
    """
    import pandas as pd

    golden_df = pd.read_parquet(golden_record_parquet)
    clusters_df = pd.read_parquet(clusters_parquet)
    members_by_master: dict[str, list[str]] = (
        clusters_df.groupby("master_customer_id")["crm_customer_id"].apply(list).to_dict()
    )

    n = 0
    for row in golden_df.itertuples(index=False):
        members = members_by_master.get(row.master_customer_id, [])
        upsert_golden_record(
            conn,
            master_customer_id=row.master_customer_id,
            members=members,
            canonical_name=row.canonical_name,
            canonical_email=row.canonical_email,
            canonical_phone=row.canonical_phone,
            city=row.city,
            state=row.state,
            match_confidence=1.0 if len(members) <= 1 else None,
            created_at=str(row.created_at) if pd.notna(row.created_at) else None,
            updated_at=str(row.updated_at) if pd.notna(row.updated_at) else None,
        )
        n += 1
    return n


def _most_recent_nonnull(a: GoldenRecord, b: GoldenRecord, field: str) -> tuple[object, str]:
    """Returns (winning_value, winning_master_id) -- mirrors
    `mdm/survivorship/rules.py::_most_recently_updated`'s tie-break."""
    a_val, b_val = getattr(a, field), getattr(b, field)
    a_ts = a.updated_at or ""
    b_ts = b.updated_at or ""
    ordered = sorted(
        [(a_ts, a_val, a.master_customer_id), (b_ts, b_val, b.master_customer_id)],
        key=lambda t: t[0],
        reverse=True,
    )
    for _, val, mid in ordered:
        if val is not None and str(val).strip():
            return val, mid
    # both null -- fall back to the more-recent record's (null) value
    return ordered[0][1], ordered[0][2]


def merge(
    conn: sqlite3.Connection,
    master_id_a: str,
    master_id_b: str,
    *,
    actor: str,
    reason: str | None = None,
    match_confidence: float | None = None,
) -> int:
    """Merge golden record `master_id_b` into `master_id_a`.

    Returns the `merge_events.id` -- pass this to `unmerge()` to reverse.
    `master_id_a` survives as the surviving master id; `master_id_b`'s row
    is removed and its members are reassigned.
    """
    if master_id_a == master_id_b:
        raise ValueError("Cannot merge a golden record into itself")

    rec_a = get_golden_record(conn, master_id_a)
    rec_b = get_golden_record(conn, master_id_b)
    if rec_a is None or rec_b is None:
        raise ValueError(f"Both golden records must exist: {master_id_a}={rec_a}, {master_id_b}={rec_b}")

    members_a = get_members(conn, master_id_a)
    members_b = get_members(conn, master_id_b)

    before_snapshot = {
        "golden_records": {master_id_a: rec_a.as_dict(), master_id_b: rec_b.as_dict()},
        "cluster_members": {master_id_a: members_a, master_id_b: members_b},
    }

    merged_fields: dict[str, object] = {}
    winners: dict[str, str] = {}
    for field in GOLDEN_RECORD_FIELDS:
        value, winner = _most_recent_nonnull(rec_a, rec_b, field)
        merged_fields[field] = value
        winners[field] = winner

    created_at_candidates = [c for c in (rec_a.created_at, rec_b.created_at) if c]
    updated_at_candidates = [c for c in (rec_a.updated_at, rec_b.updated_at) if c]
    merged_created_at = min(created_at_candidates) if created_at_candidates else None
    merged_updated_at = max(updated_at_candidates) if updated_at_candidates else None

    if match_confidence is None:
        confs = [c for c in (rec_a.match_confidence, rec_b.match_confidence) if c is not None]
        match_confidence = min(confs) if confs else None  # weakest-link: conservative

    merged_members = sorted(set(members_a) | set(members_b))
    now = _now()

    conn.execute("DELETE FROM golden_records WHERE master_customer_id = ?", (master_id_b,))
    conn.execute("DELETE FROM cluster_members WHERE master_customer_id = ?", (master_id_b,))
    merged_record = upsert_golden_record(
        conn,
        master_customer_id=master_id_a,
        members=merged_members,
        match_confidence=match_confidence,
        created_at=merged_created_at,
        updated_at=merged_updated_at,
        **merged_fields,
    )

    after_snapshot = {
        "golden_records": {master_id_a: merged_record.as_dict()},
        "cluster_members": {master_id_a: merged_members},
    }

    cur = conn.execute(
        "INSERT INTO merge_events (operation, master_id_a, master_id_b, before_json, after_json, actor, reason, created_at) "
        "VALUES ('merge', ?, ?, ?, ?, ?, ?, ?)",
        (master_id_a, master_id_b, json.dumps(before_snapshot), json.dumps(after_snapshot), actor, reason, now),
    )
    conn.commit()
    event_id = int(cur.lastrowid)

    for field in GOLDEN_RECORD_FIELDS:
        old_value = getattr(rec_a, field)
        new_value = merged_fields[field]
        if old_value != new_value:
            conn.execute(
                "INSERT INTO golden_record_history (master_customer_id, field, old_value, new_value, cause_type, cause_id, actor, changed_at) "
                "VALUES (?, ?, ?, ?, 'merge', ?, ?, ?)",
                (master_id_a, field, old_value, new_value, str(event_id), actor, now),
            )
    conn.commit()

    log_lineage(
        conn,
        entity_type="golden_record",
        entity_id=master_id_a,
        operation="merge",
        actor=actor,
        occurred_at=now,
        details_json=json.dumps({"absorbed": master_id_b, "merge_event_id": event_id, "reason": reason}),
    )
    return event_id


def unmerge(conn: sqlite3.Connection, merge_event_id: int, *, actor: str, reason: str | None = None) -> int:
    """Reverse a prior `merge()` by reconstructing both golden records
    exactly as they were from the stored `before_json` snapshot.

    Returns the new `merge_events.id` for this 'unmerge' event. Raises
    `ValueError` if the event doesn't exist, isn't a 'merge', or was
    already reverted.
    """
    row = conn.execute("SELECT * FROM merge_events WHERE id = ?", (merge_event_id,)).fetchone()
    if row is None:
        raise ValueError(f"No merge_events row with id={merge_event_id}")
    if row["operation"] != "merge":
        raise ValueError(f"merge_events {merge_event_id} is a {row['operation']!r} event, not 'merge' -- cannot unmerge")
    if row["reverted"]:
        raise ValueError(f"merge_events {merge_event_id} was already reverted")

    before = json.loads(row["before_json"])
    master_id_a, master_id_b = row["master_id_a"], row["master_id_b"]
    now = _now()

    current_merged = get_golden_record(conn, master_id_a)
    current_merged_dict = current_merged.as_dict() if current_merged else {}

    # Restore both original rows exactly from the snapshot.
    conn.execute("DELETE FROM golden_records WHERE master_customer_id IN (?, ?)", (master_id_a, master_id_b))
    conn.execute("DELETE FROM cluster_members WHERE master_customer_id IN (?, ?)", (master_id_a, master_id_b))
    for mid, rec_dict in before["golden_records"].items():
        upsert_golden_record(
            conn,
            master_customer_id=mid,
            members=before["cluster_members"][mid],
            canonical_name=rec_dict["canonical_name"],
            canonical_email=rec_dict["canonical_email"],
            canonical_phone=rec_dict["canonical_phone"],
            city=rec_dict["city"],
            state=rec_dict["state"],
            match_confidence=rec_dict["match_confidence"],
            created_at=rec_dict["created_at"],
            updated_at=rec_dict["updated_at"],
        )

    cur = conn.execute(
        "INSERT INTO merge_events (operation, master_id_a, master_id_b, before_json, after_json, actor, reason, created_at, reverses_event_id) "
        "VALUES ('unmerge', ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            master_id_a, master_id_b, json.dumps({"golden_records": {master_id_a: current_merged_dict}}),
            json.dumps(before), actor, reason, now, merge_event_id,
        ),
    )
    conn.commit()
    unmerge_event_id = int(cur.lastrowid)

    conn.execute("UPDATE merge_events SET reverted = 1 WHERE id = ?", (merge_event_id,))
    conn.commit()

    for mid, rec_dict in before["golden_records"].items():
        for field in GOLDEN_RECORD_FIELDS:
            old_value = current_merged_dict.get(field) if mid == master_id_a else None
            new_value = rec_dict[field]
            if old_value != new_value:
                conn.execute(
                    "INSERT INTO golden_record_history (master_customer_id, field, old_value, new_value, cause_type, cause_id, actor, changed_at) "
                    "VALUES (?, ?, ?, ?, 'unmerge', ?, ?, ?)",
                    (mid, field, old_value, new_value, str(unmerge_event_id), actor, now),
                )
    conn.commit()

    log_lineage(
        conn,
        entity_type="golden_record",
        entity_id=master_id_a,
        operation="unmerge",
        actor=actor,
        occurred_at=now,
        details_json=json.dumps({"restored": master_id_b, "reverses_merge_event_id": merge_event_id, "reason": reason}),
    )
    return unmerge_event_id


def get_golden_record_history(conn: sqlite3.Connection, master_customer_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM golden_record_history WHERE master_customer_id = ? ORDER BY id ASC",
        (master_customer_id,),
    ).fetchall()
    return [dict(r) for r in rows]
