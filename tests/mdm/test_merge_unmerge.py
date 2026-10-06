"""Tests for `mdm/governance/merge_ops.py` -- the real, reversible
merge/unmerge operation. No mocks: real SQLite (`:memory:`), real
before/after JSON snapshots, and the central assertion every test here
cares about is that `unmerge()` restores EXACTLY the prior state, not an
approximation of it.
"""
from __future__ import annotations

import pytest

from mdm.governance import db, merge_ops


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


def _seed_two_records(conn):
    rec_a = merge_ops.upsert_golden_record(
        conn,
        master_customer_id="MC0001",
        members=["CRM0001"],
        canonical_name="Caleb Garcia",
        canonical_email="caleb@example.net",
        canonical_phone="5511900000001",
        city="Curitiba",
        state="PR",
        match_confidence=1.0,
        created_at="2024-01-01T00:00:00+00:00",
        updated_at="2024-06-01T00:00:00+00:00",
    )
    rec_b = merge_ops.upsert_golden_record(
        conn,
        master_customer_id="MC0002",
        members=["CRM0002"],
        canonical_name="C. Garcia",
        canonical_email="caleb.garcia@example.net",
        canonical_phone="5511900000002",
        city="Curitiba",
        state="PR",
        match_confidence=1.0,
        created_at="2024-02-01T00:00:00+00:00",
        updated_at="2025-01-01T00:00:00+00:00",  # more recent than rec_a
    )
    return rec_a, rec_b


def test_merge_combines_members_and_picks_most_recently_updated_field_values(conn):
    _seed_two_records(conn)

    merge_ops.merge(conn, "MC0001", "MC0002", actor="steward1", reason="confirmed duplicate")

    merged = merge_ops.get_golden_record(conn, "MC0001")
    assert merged is not None
    # MC0002 was more recently updated -> its values win per the
    # most-recently-updated tie-break.
    assert merged.canonical_email == "caleb.garcia@example.net"
    assert merged.canonical_phone == "5511900000002"
    assert merge_ops.get_golden_record(conn, "MC0002") is None  # absorbed

    members = merge_ops.get_members(conn, "MC0001")
    assert sorted(members) == ["CRM0001", "CRM0002"]


def test_merge_confidence_is_weakest_link_by_default(conn):
    merge_ops.upsert_golden_record(conn, master_customer_id="MC0001", members=["CRM0001"], match_confidence=0.95)
    merge_ops.upsert_golden_record(conn, master_customer_id="MC0002", members=["CRM0002"], match_confidence=0.60)

    merge_ops.merge(conn, "MC0001", "MC0002", actor="steward1")

    merged = merge_ops.get_golden_record(conn, "MC0001")
    assert merged.match_confidence == 0.60


def test_merge_rejects_self_merge(conn):
    merge_ops.upsert_golden_record(conn, master_customer_id="MC0001", members=["CRM0001"])
    with pytest.raises(ValueError, match="itself"):
        merge_ops.merge(conn, "MC0001", "MC0001", actor="steward1")


def test_merge_requires_both_records_to_exist(conn):
    merge_ops.upsert_golden_record(conn, master_customer_id="MC0001", members=["CRM0001"])
    with pytest.raises(ValueError, match="must exist"):
        merge_ops.merge(conn, "MC0001", "MC9999", actor="steward1")


def test_unmerge_restores_exact_prior_state(conn):
    rec_a_before, rec_b_before = _seed_two_records(conn)

    event_id = merge_ops.merge(conn, "MC0001", "MC0002", actor="steward1", reason="confirmed duplicate")
    merge_ops.unmerge(conn, event_id, actor="steward1", reason="was a false merge")

    restored_a = merge_ops.get_golden_record(conn, "MC0001")
    restored_b = merge_ops.get_golden_record(conn, "MC0002")

    assert restored_a.as_dict() == rec_a_before.as_dict()
    assert restored_b.as_dict() == rec_b_before.as_dict()
    assert merge_ops.get_members(conn, "MC0001") == ["CRM0001"]
    assert merge_ops.get_members(conn, "MC0002") == ["CRM0002"]


def test_unmerge_marks_original_merge_event_reverted(conn):
    _seed_two_records(conn)
    event_id = merge_ops.merge(conn, "MC0001", "MC0002", actor="steward1")
    merge_ops.unmerge(conn, event_id, actor="steward1")

    row = conn.execute("SELECT * FROM merge_events WHERE id = ?", (event_id,)).fetchone()
    assert row["reverted"] == 1


def test_cannot_unmerge_the_same_event_twice(conn):
    _seed_two_records(conn)
    event_id = merge_ops.merge(conn, "MC0001", "MC0002", actor="steward1")
    merge_ops.unmerge(conn, event_id, actor="steward1")

    with pytest.raises(ValueError, match="already reverted"):
        merge_ops.unmerge(conn, event_id, actor="steward1")


def test_cannot_unmerge_unknown_event(conn):
    with pytest.raises(ValueError, match="No merge_events row"):
        merge_ops.unmerge(conn, 9999, actor="steward1")


def test_merge_then_unmerge_round_trip_can_be_merged_again(conn):
    """A real-world sanity check: after undoing a merge, the two records
    are independent again and can be re-merged (e.g. with a corrected
    `match_confidence` after a steward re-reviews)."""
    _seed_two_records(conn)
    event_id = merge_ops.merge(conn, "MC0001", "MC0002", actor="steward1")
    merge_ops.unmerge(conn, event_id, actor="steward1")

    second_event_id = merge_ops.merge(conn, "MC0001", "MC0002", actor="steward2", match_confidence=0.99)
    assert second_event_id != event_id
    merged_again = merge_ops.get_golden_record(conn, "MC0001")
    assert merged_again.match_confidence == 0.99


def test_golden_record_history_logs_changed_fields_only(conn):
    _seed_two_records(conn)
    merge_ops.merge(conn, "MC0001", "MC0002", actor="steward1")

    history = merge_ops.get_golden_record_history(conn, "MC0001")
    fields_changed = {h["field"] for h in history}
    # canonical_name/canonical_email/canonical_phone changed (MC0002, the
    # more-recently-updated record, won each); city/state were identical
    # between the two records ("Curitiba"/"PR" on both) and must NOT appear
    # -- the history log only records actual changes, not every field.
    assert fields_changed == {"canonical_name", "canonical_email", "canonical_phone"}
    assert "city" not in fields_changed
    assert "state" not in fields_changed
    for h in history:
        assert h["cause_type"] == "merge"


def test_merge_and_unmerge_each_write_a_lineage_event(conn):
    _seed_two_records(conn)
    event_id = merge_ops.merge(conn, "MC0001", "MC0002", actor="steward1")
    merge_ops.unmerge(conn, event_id, actor="steward1")

    rows = conn.execute(
        "SELECT operation FROM lineage_events WHERE entity_type = 'golden_record' ORDER BY id"
    ).fetchall()
    assert [r["operation"] for r in rows] == ["merge", "unmerge"]
