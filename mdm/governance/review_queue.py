"""Human review queue for HUMAN_REVIEW-band candidate pairs.

`mdm/entity_resolution/run.py` already computes a `human_review_queue`
DataFrame (candidates with `match_probability` between
`HUMAN_REVIEW_THRESHOLD` and `AUTO_MATCH_THRESHOLD`) and writes it to
`data/mdm/human_review_queue.parquet` -- but that file is a point-in-time
snapshot with no state: there is nowhere to record that a human looked at
pair X and said "yes, merge" or "no, distinct". This module is that
missing state machine: every enqueued pair is `pending` until a human
`approve()`s or `reject()`s it, and the decision (who, when, why) is kept
forever, not overwritten.

Deliberately decoupled from `merge_ops.merge()`: approving a review item
means "a human confirmed this is a true match", it doesn't by itself
mutate any golden record. `approve_and_merge()` composes the two for the
common case.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from mdm.governance.db import log_lineage

# Mirrors mdm/entity_resolution/run.py's AUTO_MATCH_THRESHOLD / HUMAN_REVIEW_THRESHOLD
# (0.90 / 0.55) -- duplicated as constants here (rather than imported) so this
# governance module has no import-time dependency on the pipeline module, which
# itself eagerly imports sklearn/mlflow; a pure review-queue unit test should not
# need either installed to run. Values are re-asserted equal to the pipeline's
# in test_review_queue.py so the two can never silently drift.
AUTO_MATCH_THRESHOLD = 0.90
HUMAN_REVIEW_THRESHOLD = 0.55


@dataclass(frozen=True)
class ReviewItem:
    id: int
    id_1: str
    id_2: str
    match_probability: float
    tier: str
    status: str
    created_at: str
    decided_at: str | None
    decided_by: str | None
    decision_reason: str | None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_item(row: sqlite3.Row) -> ReviewItem:
    return ReviewItem(
        id=row["id"],
        id_1=row["id_1"],
        id_2=row["id_2"],
        match_probability=row["match_probability"],
        tier=row["tier"],
        status=row["status"],
        created_at=row["created_at"],
        decided_at=row["decided_at"],
        decided_by=row["decided_by"],
        decision_reason=row["decision_reason"],
    )


def enqueue(
    conn: sqlite3.Connection,
    *,
    id_1: str,
    id_2: str,
    match_probability: float,
    tier: str = "ml",
) -> ReviewItem:
    """Enqueue a candidate pair for human review.

    Raises `ValueError` if `match_probability` is outside the HUMAN_REVIEW
    band -- a pair that's already AUTO_MATCH or DISTINCT has no business
    sitting in a queue meant for genuinely ambiguous cases.
    """
    if not (HUMAN_REVIEW_THRESHOLD <= match_probability < AUTO_MATCH_THRESHOLD):
        raise ValueError(
            f"match_probability={match_probability} is outside the HUMAN_REVIEW band "
            f"[{HUMAN_REVIEW_THRESHOLD}, {AUTO_MATCH_THRESHOLD}) -- not eligible for review queue"
        )
    id_1, id_2 = sorted((id_1, id_2))
    now = _now()
    cur = conn.execute(
        "INSERT INTO review_queue (id_1, id_2, match_probability, tier, status, created_at) "
        "VALUES (?, ?, ?, ?, 'pending', ?)",
        (id_1, id_2, match_probability, tier, now),
    )
    conn.commit()
    item_id = int(cur.lastrowid)
    log_lineage(
        conn,
        entity_type="review_queue",
        entity_id=str(item_id),
        operation="enqueue",
        actor="pipeline",
        occurred_at=now,
        details_json=f'{{"id_1": "{id_1}", "id_2": "{id_2}", "match_probability": {match_probability}}}',
    )
    return get(conn, item_id)  # type: ignore[return-value]


def get(conn: sqlite3.Connection, item_id: int) -> ReviewItem | None:
    row = conn.execute("SELECT * FROM review_queue WHERE id = ?", (item_id,)).fetchone()
    return _row_to_item(row) if row else None


def list_pending(conn: sqlite3.Connection) -> list[ReviewItem]:
    rows = conn.execute(
        "SELECT * FROM review_queue WHERE status = 'pending' ORDER BY created_at ASC"
    ).fetchall()
    return [_row_to_item(r) for r in rows]


def list_all(conn: sqlite3.Connection) -> list[ReviewItem]:
    rows = conn.execute("SELECT * FROM review_queue ORDER BY id ASC").fetchall()
    return [_row_to_item(r) for r in rows]


def _decide(
    conn: sqlite3.Connection, item_id: int, *, new_status: str, decided_by: str, reason: str | None
) -> ReviewItem:
    item = get(conn, item_id)
    if item is None:
        raise ValueError(f"No review item with id={item_id}")
    if item.status != "pending":
        raise ValueError(
            f"Review item {item_id} already decided (status={item.status!r}) -- cannot re-decide"
        )
    now = _now()
    conn.execute(
        "UPDATE review_queue SET status = ?, decided_at = ?, decided_by = ?, decision_reason = ? WHERE id = ?",
        (new_status, now, decided_by, reason, item_id),
    )
    conn.commit()
    log_lineage(
        conn,
        entity_type="review_queue",
        entity_id=str(item_id),
        operation=new_status,
        actor=decided_by,
        occurred_at=now,
        details_json=f"{{\"reason\": {reason!r}}}",
    )
    return get(conn, item_id)  # type: ignore[return-value]


def approve(conn: sqlite3.Connection, item_id: int, *, decided_by: str, reason: str | None = None) -> ReviewItem:
    return _decide(conn, item_id, new_status="approved", decided_by=decided_by, reason=reason)


def reject(conn: sqlite3.Connection, item_id: int, *, decided_by: str, reason: str | None = None) -> ReviewItem:
    return _decide(conn, item_id, new_status="rejected", decided_by=decided_by, reason=reason)
