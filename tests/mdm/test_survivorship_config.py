"""Tests for `mdm/governance/survivorship_config.py`.

Builds small `pd.Series` member-record fixtures (no mocks of the rule
logic itself) and checks:
1. The default config reproduces `mdm/survivorship/rules.py`'s hardcoded
   decisions exactly (the whole point of having a default).
2. The new `source_priority` strategy -- impossible to exercise against
   the real CRM-only dataset -- actually works on a synthetic multi-source
   fixture.
3. `build_golden_records()`'s new `rules=` parameter plugs a config-built
   rule set end to end.
"""
from __future__ import annotations

import pandas as pd
import pytest

from mdm.golden_record.build import build_golden_records
from mdm.governance.survivorship_config import (
    DEFAULT_STRATEGY_BY_FIELD,
    build_rules_from_config,
    load_survivorship_config,
)
from mdm.survivorship.rules import SURVIVORSHIP_RULES


def _member(crm_customer_id, **kwargs):
    base = {
        "crm_customer_id": crm_customer_id,
        "name": None,
        "email": None,
        "phone": None,
        "city": None,
        "state": None,
        "updated_at": pd.NaT,
        "source": None,
    }
    base.update(kwargs)
    return pd.Series(base)


def test_default_config_round_trips_without_a_yaml_file(tmp_path):
    config = load_survivorship_config(path=tmp_path / "does_not_exist.yaml")
    assert config == DEFAULT_STRATEGY_BY_FIELD


def test_default_config_reproduces_hardcoded_rules_decision(tmp_path):
    records = [
        _member("CRM001", name="Caleb J. Silva", email="a@x.com", updated_at=pd.Timestamp("2024-01-01")),
        _member("CRM002", name="Caleb Junior Silva", email="b@x.com", updated_at=pd.Timestamp("2025-01-01")),
    ]
    config = load_survivorship_config(path=tmp_path / "missing.yaml")
    configured_rules = build_rules_from_config(config)

    hardcoded_decision = SURVIVORSHIP_RULES["canonical_name"](records)
    configured_decision = configured_rules["canonical_name"](records)
    assert configured_decision.winning_value == hardcoded_decision.winning_value
    assert configured_decision.winning_value == "Caleb Junior Silva"

    hardcoded_email = SURVIVORSHIP_RULES["canonical_email"](records)
    configured_email = configured_rules["canonical_email"](records)
    assert configured_email.winning_value == hardcoded_email.winning_value == "b@x.com"


def test_source_priority_strategy_picks_highest_priority_source():
    records = [
        _member("CRM001", email="old-marketing@x.com", source="Marketing", updated_at=pd.Timestamp("2025-06-01")),
        _member("CRM002", email="crm-system-of-record@x.com", source="CRM", updated_at=pd.Timestamp("2024-01-01")),
    ]
    config = {
        "canonical_email": {
            "strategy": "source_priority",
            "params": {"value_field": "email", "priority": ["CRM", "Olist", "Marketing"]},
        }
    }
    rules = build_rules_from_config(config)
    decision = rules["canonical_email"](records)

    # CRM wins even though Marketing's record is more recently updated --
    # source priority, not recency, is the whole point of this strategy.
    assert decision.winning_value == "crm-system-of-record@x.com"
    assert decision.rule_applied == "source_priority"


def test_source_priority_ties_within_same_source_break_by_recency():
    records = [
        _member("CRM001", email="older@x.com", source="CRM", updated_at=pd.Timestamp("2023-01-01")),
        _member("CRM002", email="newer@x.com", source="CRM", updated_at=pd.Timestamp("2025-01-01")),
    ]
    config = {"canonical_email": {"strategy": "source_priority", "params": {"value_field": "email", "priority": ["CRM"]}}}
    rules = build_rules_from_config(config)
    decision = rules["canonical_email"](records)
    assert decision.winning_value == "newer@x.com"


def test_source_priority_defaults_missing_source_to_crm():
    """The real dataset has no `source` column at all -- confirms the
    documented degenerate-to-single-source behaviour."""
    records = [
        _member("CRM001", email="a@x.com", updated_at=pd.Timestamp("2024-01-01")),
        _member("CRM002", email="b@x.com", updated_at=pd.Timestamp("2025-01-01")),
    ]
    config = {
        "canonical_email": {
            "strategy": "source_priority",
            "params": {"value_field": "email", "priority": ["CRM", "Olist"], "default_source": "CRM"},
        }
    }
    rules = build_rules_from_config(config)
    decision = rules["canonical_email"](records)
    # Both default to "CRM" -> tie broken by recency.
    assert decision.winning_value == "b@x.com"


def test_unknown_strategy_name_raises():
    with pytest.raises(ValueError, match="Unknown survivorship strategy"):
        build_rules_from_config({"canonical_email": {"strategy": "made_up_strategy"}})


def test_build_golden_records_accepts_configured_rules_end_to_end():
    customers = pd.DataFrame(
        [
            {
                "crm_customer_id": "CRM001", "name": "Caleb Silva", "email": "a@x.com", "phone": "1",
                "city": "Curitiba", "state": "PR",
                "created_at": pd.Timestamp("2024-01-01"), "updated_at": pd.Timestamp("2024-01-01"),
            },
            {
                "crm_customer_id": "CRM002", "name": "Caleb S.", "email": "b@x.com", "phone": "2",
                "city": "Curitiba", "state": "PR",
                "created_at": pd.Timestamp("2024-02-01"), "updated_at": pd.Timestamp("2025-01-01"),
            },
        ]
    )
    clusters = {"MC001": ["CRM001", "CRM002"]}
    config = load_survivorship_config(path=None)  # defaults
    rules = build_rules_from_config(config)

    golden_default, _ = build_golden_records(customers, clusters)  # uses hardcoded SURVIVORSHIP_RULES
    golden_configured, _ = build_golden_records(customers, clusters, rules=rules)

    assert golden_default.iloc[0]["canonical_email"] == golden_configured.iloc[0]["canonical_email"]
    assert golden_default.iloc[0]["canonical_name"] == golden_configured.iloc[0]["canonical_name"]
