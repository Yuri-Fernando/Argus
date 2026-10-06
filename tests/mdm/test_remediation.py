"""Tests for `mdm/governance/remediation.py`."""
from __future__ import annotations

import pytest

from mdm.governance import db, merge_ops, remediation


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    merge_ops.upsert_golden_record(
        c,
        master_customer_id="MC0001",
        members=["CRM0001", "CRM0002"],
        canonical_email="wrong-email@example.net",
        canonical_name="Caleb Garcia",
    )
    yield c
    c.close()


def test_open_case_requires_known_field(conn):
    with pytest.raises(ValueError, match="must be one of"):
        remediation.open_case(
            conn, master_customer_id="MC0001", field="not_a_field", description="x", opened_by="steward1"
        )


def test_open_case_requires_existing_golden_record(conn):
    with pytest.raises(ValueError, match="No golden record"):
        remediation.open_case(
            conn, master_customer_id="MC9999", field="canonical_email", description="x", opened_by="steward1"
        )


def test_open_case_creates_open_case(conn):
    case = remediation.open_case(
        conn,
        master_customer_id="MC0001",
        field="canonical_email",
        description="email looks like it came from the wrong source record after a false merge",
        opened_by="steward1",
    )
    assert case.status == "open"
    assert case.master_customer_id == "MC0001"


def test_apply_correction_updates_golden_record_and_case(conn):
    case = remediation.open_case(
        conn, master_customer_id="MC0001", field="canonical_email", description="bad email", opened_by="steward1"
    )
    applied = remediation.apply_correction(
        conn, case.id, correction_value="correct@example.net", applied_by="steward1"
    )

    assert applied.status == "applied"
    assert applied.correction_value == "correct@example.net"

    record = merge_ops.get_golden_record(conn, "MC0001")
    assert record.canonical_email == "correct@example.net"
    # Untouched field stays untouched.
    assert record.canonical_name == "Caleb Garcia"


def test_apply_correction_logs_golden_record_history(conn):
    case = remediation.open_case(
        conn, master_customer_id="MC0001", field="canonical_email", description="bad email", opened_by="steward1"
    )
    remediation.apply_correction(conn, case.id, correction_value="correct@example.net", applied_by="steward1")

    history = merge_ops.get_golden_record_history(conn, "MC0001")
    assert len(history) == 1
    assert history[0]["field"] == "canonical_email"
    assert history[0]["old_value"] == "wrong-email@example.net"
    assert history[0]["new_value"] == "correct@example.net"
    assert history[0]["cause_type"] == "remediation"
    assert history[0]["cause_id"] == str(case.id)


def test_cannot_apply_correction_to_non_open_case(conn):
    case = remediation.open_case(
        conn, master_customer_id="MC0001", field="canonical_email", description="bad email", opened_by="steward1"
    )
    remediation.apply_correction(conn, case.id, correction_value="correct@example.net", applied_by="steward1")

    with pytest.raises(ValueError, match="not open"):
        remediation.apply_correction(conn, case.id, correction_value="other@example.net", applied_by="steward1")


def test_close_case_without_correction(conn):
    case = remediation.open_case(
        conn, master_customer_id="MC0001", field="canonical_email", description="investigated, was fine", opened_by="steward1"
    )
    closed = remediation.close_case(conn, case.id, closed_by="steward1")
    assert closed.status == "closed"
    # Golden record untouched.
    record = merge_ops.get_golden_record(conn, "MC0001")
    assert record.canonical_email == "wrong-email@example.net"


def test_list_cases_filters_by_status(conn):
    open_case = remediation.open_case(
        conn, master_customer_id="MC0001", field="canonical_email", description="a", opened_by="steward1"
    )
    other_case = remediation.open_case(
        conn, master_customer_id="MC0001", field="canonical_name", description="b", opened_by="steward1"
    )
    remediation.apply_correction(conn, other_case.id, correction_value="Fixed Name", applied_by="steward1")

    assert [c.id for c in remediation.list_cases(conn, status="open")] == [open_case.id]
    assert [c.id for c in remediation.list_cases(conn, status="applied")] == [other_case.id]
    assert len(remediation.list_cases(conn)) == 2
