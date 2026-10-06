"""Remediation workflow: open a case against a bad golden-record value,
apply a correction, track it in `golden_record_history` and
`lineage_events`.

The motivating scenario (per the audit gap this module closes): a false
merge (see `metrics.py`) or a bad source record poisoned a golden-record
field -- e.g. `canonical_email` survived from the wrong source record.
A `data_steward` (per `governance/access_control.md`'s role definition)
needs a real, tracked way to: (1) flag it (`open_case`), (2) fix it
(`apply_correction`), (3) have the fix show up in the same audit trail as
every other golden-record change, not as an untracked manual SQL UPDATE.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from mdm.governance.db import log_lineage
from mdm.governance.merge_ops import GOLDEN_RECORD_FIELDS, get_golden_record


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class RemediationCase:
    id: int
    master_customer_id: str
    field: str
    description: str
    status: str
    opened_by: str
    opened_at: str
    correction_value: str | None
    applied_by: str | None
    applied_at: str | None


def _row_to_case(row: sqlite3.Row) -> RemediationCase:
    return RemediationCase(**{k: row[k] for k in RemediationCase.__dataclass_fields__})


def open_case(
    conn: sqlite3.Connection,
    *,
    master_customer_id: str,
    field: str,
    description: str,
    opened_by: str,
) -> RemediationCase:
    if field not in GOLDEN_RECORD_FIELDS:
        raise ValueError(f"field {field!r} must be one of {GOLDEN_RECORD_FIELDS}")
    if get_golden_record(conn, master_customer_id) is None:
        raise ValueError(f"No golden record {master_customer_id!r} to open a case against")

    now = _now()
    cur = conn.execute(
        "INSERT INTO remediation_cases (master_customer_id, field, description, status, opened_by, opened_at) "
        "VALUES (?, ?, ?, 'open', ?, ?)",
        (master_customer_id, field, description, opened_by, now),
    )
    conn.commit()
    case_id = int(cur.lastrowid)
    log_lineage(
        conn,
        entity_type="remediation_case",
        entity_id=str(case_id),
        operation="open",
        actor=opened_by,
        occurred_at=now,
        details_json=f'{{"master_customer_id": "{master_customer_id}", "field": "{field}"}}',
    )
    return get_case(conn, case_id)  # type: ignore[return-value]


def get_case(conn: sqlite3.Connection, case_id: int) -> RemediationCase | None:
    row = conn.execute("SELECT * FROM remediation_cases WHERE id = ?", (case_id,)).fetchone()
    return _row_to_case(row) if row else None


def list_cases(conn: sqlite3.Connection, *, status: str | None = None) -> list[RemediationCase]:
    if status is None:
        rows = conn.execute("SELECT * FROM remediation_cases ORDER BY id ASC").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM remediation_cases WHERE status = ? ORDER BY id ASC", (status,)
        ).fetchall()
    return [_row_to_case(r) for r in rows]


def apply_correction(
    conn: sqlite3.Connection, case_id: int, *, correction_value: str, applied_by: str
) -> RemediationCase:
    """Apply `correction_value` to the case's golden-record field,
    recording the before/after in `golden_record_history` with
    `cause_type='remediation'` and the case id."""
    case = get_case(conn, case_id)
    if case is None:
        raise ValueError(f"No remediation case with id={case_id}")
    if case.status != "open":
        raise ValueError(f"Case {case_id} is not open (status={case.status!r}) -- cannot apply a correction")

    record = get_golden_record(conn, case.master_customer_id)
    if record is None:
        raise ValueError(f"Golden record {case.master_customer_id!r} no longer exists (merged/deleted?)")
    old_value = getattr(record, case.field)

    now = _now()
    conn.execute(
        f"UPDATE golden_records SET {case.field} = ?, updated_at = ? WHERE master_customer_id = ?",
        (correction_value, now, case.master_customer_id),
    )
    conn.execute(
        "UPDATE remediation_cases SET status = 'applied', correction_value = ?, applied_by = ?, applied_at = ? WHERE id = ?",
        (correction_value, applied_by, now, case_id),
    )
    conn.commit()

    conn.execute(
        "INSERT INTO golden_record_history (master_customer_id, field, old_value, new_value, cause_type, cause_id, actor, changed_at) "
        "VALUES (?, ?, ?, ?, 'remediation', ?, ?, ?)",
        (case.master_customer_id, case.field, old_value, correction_value, str(case_id), applied_by, now),
    )
    conn.commit()

    log_lineage(
        conn,
        entity_type="golden_record",
        entity_id=case.master_customer_id,
        operation="remediation_applied",
        actor=applied_by,
        occurred_at=now,
        details_json=f'{{"case_id": {case_id}, "field": "{case.field}", "old_value": {old_value!r}, "new_value": {correction_value!r}}}',
    )
    return get_case(conn, case_id)  # type: ignore[return-value]


def close_case(conn: sqlite3.Connection, case_id: int, *, closed_by: str) -> RemediationCase:
    """Close a case without applying a correction (e.g. investigated and
    found to be a non-issue)."""
    case = get_case(conn, case_id)
    if case is None:
        raise ValueError(f"No remediation case with id={case_id}")
    if case.status == "closed":
        raise ValueError(f"Case {case_id} already closed")

    now = _now()
    conn.execute("UPDATE remediation_cases SET status = 'closed' WHERE id = ?", (case_id,))
    conn.commit()
    log_lineage(
        conn,
        entity_type="remediation_case",
        entity_id=str(case_id),
        operation="close",
        actor=closed_by,
        occurred_at=now,
        details_json=None,
    )
    return get_case(conn, case_id)  # type: ignore[return-value]
