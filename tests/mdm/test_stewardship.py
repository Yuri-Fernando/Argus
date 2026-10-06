"""Tests for `mdm/governance/stewardship.py` -- real SQLite (`:memory:`),
no mocks: every assertion reads back through the same public functions a
caller would use.
"""
from __future__ import annotations

import pytest

from mdm.governance import db, stewardship


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


def test_assign_steward_creates_current_assignment(conn):
    assignment = stewardship.assign_steward(
        conn, domain="customer", attribute="canonical_email", steward="alice", assigned_by="pm_morgan"
    )
    assert assignment.steward == "alice"
    assert assignment.is_current is True

    current = stewardship.get_current_steward(conn, domain="customer", attribute="canonical_email")
    assert current is not None
    assert current.steward == "alice"


def test_reassigning_steward_supersedes_previous_and_keeps_history(conn):
    stewardship.assign_steward(conn, domain="customer", attribute="canonical_email", steward="alice", assigned_by="pm")
    stewardship.assign_steward(
        conn, domain="customer", attribute="canonical_email", steward="bob", assigned_by="pm", reason="alice offboarded"
    )

    current = stewardship.get_current_steward(conn, domain="customer", attribute="canonical_email")
    assert current.steward == "bob"

    history = stewardship.get_steward_history(conn, domain="customer", attribute="canonical_email")
    assert [h.steward for h in history] == ["alice", "bob"]
    assert [h.is_current for h in history] == [False, True]
    assert history[1].reason == "alice offboarded"


def test_unknown_attribute_rejected(conn):
    with pytest.raises(ValueError, match="Unknown attribute"):
        stewardship.assign_steward(conn, domain="customer", attribute="not_a_real_field", steward="alice", assigned_by="pm")


def test_get_current_steward_none_when_never_assigned(conn):
    assert stewardship.get_current_steward(conn, domain="customer", attribute="city") is None


def test_list_current_stewards_filters_by_domain(conn):
    stewardship.assign_steward(conn, domain="customer", attribute="canonical_email", steward="alice", assigned_by="pm")
    stewardship.assign_steward(conn, domain="customer", attribute="canonical_phone", steward="bob", assigned_by="pm")

    all_current = stewardship.list_current_stewards(conn)
    assert len(all_current) == 2

    customer_only = stewardship.list_current_stewards(conn, domain="customer")
    assert {s.attribute for s in customer_only} == {"canonical_email", "canonical_phone"}


def test_assignment_writes_a_lineage_event(conn):
    stewardship.assign_steward(conn, domain="customer", attribute="canonical_email", steward="alice", assigned_by="pm_morgan")
    rows = conn.execute("SELECT * FROM lineage_events WHERE entity_type = 'stewardship'").fetchall()
    assert len(rows) == 1
    assert rows[0]["operation"] == "assign_steward"
    assert rows[0]["actor"] == "pm_morgan"
