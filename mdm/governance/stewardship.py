"""Data Owner / Steward assignment, with full ownership-change history.

`governance/access_control.md` already *describes* a `data_steward` role
("Approve Golden Record merges flagged HUMAN_REVIEW ... correct
survivorship decisions") -- this module is where that role actually gets
assigned to a domain/attribute and tracked over time, rather than existing
only as a line in a markdown RBAC table.

A "domain" here is the business entity (`"customer"` is the only one this
portfolio's MDM pipeline resolves -- see `mdm/README.md`); "attribute" is
one of the golden-record fields `mdm/survivorship/rules.py` already
applies a rule to (`canonical_name`, `canonical_email`, `canonical_phone`,
`city`, `state`), so stewardship assignment lines up 1:1 with the fields
that actually get survivorship decisions made about them.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from mdm.governance.db import log_lineage

# The golden-record fields `mdm/survivorship/rules.py::SURVIVORSHIP_RULES`
# makes a decision about -- stewardship is assigned per one of these, not
# per arbitrary string, so a typo'd attribute name fails loudly instead of
# silently creating an un-actionable assignment.
KNOWN_ATTRIBUTES = frozenset(
    {"canonical_name", "canonical_email", "canonical_phone", "city", "state"}
)


@dataclass(frozen=True)
class StewardAssignment:
    id: int
    domain: str
    attribute: str
    steward: str
    assigned_by: str
    assigned_at: str
    reason: str | None
    is_current: bool


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_assignment(row: sqlite3.Row) -> StewardAssignment:
    return StewardAssignment(
        id=row["id"],
        domain=row["domain"],
        attribute=row["attribute"],
        steward=row["steward"],
        assigned_by=row["assigned_by"],
        assigned_at=row["assigned_at"],
        reason=row["reason"],
        is_current=bool(row["is_current"]),
    )


def assign_steward(
    conn: sqlite3.Connection,
    *,
    domain: str,
    attribute: str,
    steward: str,
    assigned_by: str,
    reason: str | None = None,
) -> StewardAssignment:
    """Assign `steward` as owner of `domain.attribute`, superseding
    whichever assignment (if any) was current before.

    Raises `ValueError` if `attribute` isn't one of `KNOWN_ATTRIBUTES` --
    deliberately strict, so stewardship never silently tracks an attribute
    the survivorship pipeline doesn't actually produce a decision for.
    """
    if attribute not in KNOWN_ATTRIBUTES:
        raise ValueError(
            f"Unknown attribute {attribute!r} -- must be one of {sorted(KNOWN_ATTRIBUTES)}"
        )

    now = _now()
    conn.execute(
        "UPDATE stewardship_history SET is_current = 0 WHERE domain = ? AND attribute = ? AND is_current = 1",
        (domain, attribute),
    )
    conn.execute(
        "INSERT INTO stewardship_history (domain, attribute, steward, assigned_by, assigned_at, reason, is_current) "
        "VALUES (?, ?, ?, ?, ?, ?, 1)",
        (domain, attribute, steward, assigned_by, now, reason),
    )
    conn.commit()

    log_lineage(
        conn,
        entity_type="stewardship",
        entity_id=f"{domain}.{attribute}",
        operation="assign_steward",
        actor=assigned_by,
        occurred_at=now,
        details_json=f'{{"steward": "{steward}", "reason": {reason!r}}}',
    )
    return get_current_steward(conn, domain=domain, attribute=attribute)  # type: ignore[return-value]


def get_current_steward(
    conn: sqlite3.Connection, *, domain: str, attribute: str
) -> StewardAssignment | None:
    row = conn.execute(
        "SELECT * FROM stewardship_history WHERE domain = ? AND attribute = ? AND is_current = 1",
        (domain, attribute),
    ).fetchone()
    return _row_to_assignment(row) if row else None


def get_steward_history(
    conn: sqlite3.Connection, *, domain: str, attribute: str
) -> list[StewardAssignment]:
    """Oldest first, so callers can read it as a timeline."""
    rows = conn.execute(
        "SELECT * FROM stewardship_history WHERE domain = ? AND attribute = ? ORDER BY id ASC",
        (domain, attribute),
    ).fetchall()
    return [_row_to_assignment(r) for r in rows]


def list_current_stewards(conn: sqlite3.Connection, *, domain: str | None = None) -> list[StewardAssignment]:
    if domain is None:
        rows = conn.execute(
            "SELECT * FROM stewardship_history WHERE is_current = 1 ORDER BY domain, attribute"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM stewardship_history WHERE is_current = 1 AND domain = ? ORDER BY attribute",
            (domain,),
        ).fetchall()
    return [_row_to_assignment(r) for r in rows]
