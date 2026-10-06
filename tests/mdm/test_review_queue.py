"""Tests for `mdm/governance/review_queue.py`."""
from __future__ import annotations

import pytest

from mdm.governance import db, review_queue


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


def test_thresholds_match_the_pipeline_s_decision_bands():
    """`mdm/entity_resolution/run.py` defines AUTO_MATCH_THRESHOLD=0.90 and
    HUMAN_REVIEW_THRESHOLD=0.55 -- this module duplicates those constants
    (to avoid an import-time dependency on sklearn/mlflow) and this test
    is the tripwire that catches the two silently drifting apart."""
    from mdm.entity_resolution.run import AUTO_MATCH_THRESHOLD, HUMAN_REVIEW_THRESHOLD

    assert review_queue.AUTO_MATCH_THRESHOLD == AUTO_MATCH_THRESHOLD
    assert review_queue.HUMAN_REVIEW_THRESHOLD == HUMAN_REVIEW_THRESHOLD


def test_enqueue_accepts_pair_in_human_review_band(conn):
    item = review_queue.enqueue(conn, id_1="CRM002", id_2="CRM001", match_probability=0.70)
    assert item.status == "pending"
    # ids are normalized to sorted order regardless of call order
    assert (item.id_1, item.id_2) == ("CRM001", "CRM002")


@pytest.mark.parametrize("probability", [0.95, 0.90, 0.10, 0.0])
def test_enqueue_rejects_pair_outside_human_review_band(conn, probability):
    with pytest.raises(ValueError, match="outside the HUMAN_REVIEW band"):
        review_queue.enqueue(conn, id_1="a", id_2="b", match_probability=probability)


def test_list_pending_only_shows_undecided_items(conn):
    item1 = review_queue.enqueue(conn, id_1="a", id_2="b", match_probability=0.6)
    item2 = review_queue.enqueue(conn, id_1="c", id_2="d", match_probability=0.7)
    review_queue.approve(conn, item1.id, decided_by="steward1")

    pending = review_queue.list_pending(conn)
    assert [p.id for p in pending] == [item2.id]


def test_approve_records_decision_metadata(conn):
    item = review_queue.enqueue(conn, id_1="a", id_2="b", match_probability=0.6)
    decided = review_queue.approve(conn, item.id, decided_by="steward1", reason="confirmed same person")

    assert decided.status == "approved"
    assert decided.decided_by == "steward1"
    assert decided.decision_reason == "confirmed same person"
    assert decided.decided_at is not None


def test_reject_sets_status_rejected(conn):
    item = review_queue.enqueue(conn, id_1="a", id_2="b", match_probability=0.6)
    decided = review_queue.reject(conn, item.id, decided_by="steward1", reason="different people")
    assert decided.status == "rejected"


def test_cannot_decide_an_already_decided_item(conn):
    item = review_queue.enqueue(conn, id_1="a", id_2="b", match_probability=0.6)
    review_queue.approve(conn, item.id, decided_by="steward1")

    with pytest.raises(ValueError, match="already decided"):
        review_queue.reject(conn, item.id, decided_by="steward2")


def test_deciding_unknown_item_raises(conn):
    with pytest.raises(ValueError, match="No review item"):
        review_queue.approve(conn, 9999, decided_by="steward1")


def test_decisions_write_lineage_events(conn):
    item = review_queue.enqueue(conn, id_1="a", id_2="b", match_probability=0.6)
    review_queue.approve(conn, item.id, decided_by="steward1")

    rows = conn.execute(
        "SELECT * FROM lineage_events WHERE entity_type = 'review_queue' ORDER BY id"
    ).fetchall()
    operations = [r["operation"] for r in rows]
    assert operations == ["enqueue", "approved"]
