"""Configurable, per-attribute survivorship strategy.

`mdm/survivorship/rules.py` already applies a *different* rule per field
(`canonical_name` -> longest non-truncated; `canonical_email`/
`canonical_phone`/`city`/`state` -> most-recently-updated) -- so
survivorship is already per-attribute in that sense. What it isn't is
*configurable*: the field -> strategy mapping is hardcoded Python, and
the email/phone priority table DATA_MODEL.md §4 documents (`CRM > Olist >
Marketing`) can never actually run, because this portfolio's data is
CRM-only (see that module's docstring) -- there has never been a second
source to prioritize against.

This module makes the mapping config-driven (`survivorship_config.yaml`,
falling back to a default that reproduces today's hardcoded behaviour
exactly) and adds the one strategy that was structurally impossible
before: `source_priority`, a genuine multi-source winner-by-priority-list
rule. It activates on a `source` column when present on the member
records (a synthetic/test fixture can add one; the real CRM-only dataset
has none, so `source_priority` degrades to "everyone is source `CRM`",
the same single-candidate case `rules.py` already documents) --
`build_rules_from_config()` is what `mdm/golden_record/build.py::build_golden_records()`'s
new `rules=` parameter accepts.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import pandas as pd
import yaml

from mdm.survivorship.rules import (
    SurvivorshipDecision,
    _is_abbreviated,
    _most_recently_updated,
    _updated_at_sort_key,
)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "survivorship_config.yaml"

# Reproduces mdm/survivorship/rules.py::SURVIVORSHIP_RULES exactly when no
# config file is present or a field is left unspecified.
DEFAULT_STRATEGY_BY_FIELD = {
    "canonical_name": {"strategy": "longest_non_truncated"},
    "canonical_email": {"strategy": "most_recently_updated", "params": {"value_field": "email"}},
    "canonical_phone": {"strategy": "most_recently_updated", "params": {"value_field": "phone"}},
    "city": {"strategy": "most_recently_updated", "params": {"value_field": "city"}},
    "state": {"strategy": "most_recently_updated", "params": {"value_field": "state"}},
}

VALUE_FIELD_BY_GOLDEN_FIELD = {
    "canonical_email": "email",
    "canonical_phone": "phone",
    "city": "city",
    "state": "state",
}


def load_survivorship_config(path: Path | None = None) -> dict[str, dict]:
    """Load the field -> {strategy, params} mapping from YAML, falling
    back field-by-field to `DEFAULT_STRATEGY_BY_FIELD` for anything the
    file doesn't mention (including when the file doesn't exist at all)."""
    path = path or DEFAULT_CONFIG_PATH
    config = dict(DEFAULT_STRATEGY_BY_FIELD)
    if path.exists():
        with open(path, encoding="utf-8") as f:
            loaded = yaml.safe_load(f) or {}
        for field, spec in loaded.items():
            config[field] = spec
    return config


def _strategy_longest_non_truncated(golden_field: str, params: dict) -> Callable[[list[pd.Series]], SurvivorshipDecision]:
    def rule(records: list[pd.Series]) -> SurvivorshipDecision:
        candidates = [(r["crm_customer_id"], str(r.get("name") or "")) for r in records]
        candidates = [c for c in candidates if c[1].strip()]
        if not candidates:
            winner_id = records[0]["crm_customer_id"]
            losers = [r["crm_customer_id"] for r in records[1:]]
            return SurvivorshipDecision(golden_field, None, winner_id, losers, "no_non_null_value", "All member records had a null/empty name.")
        non_abbreviated = [c for c in candidates if not _is_abbreviated(c[1])]
        pool = non_abbreviated or candidates
        winner_id, winner_name = max(pool, key=lambda c: len(c[1]))
        losers = [r["crm_customer_id"] for r in records if r["crm_customer_id"] != winner_id]
        return SurvivorshipDecision(
            field=golden_field,
            winning_value=winner_name.title(),
            winning_record_id=winner_id,
            losing_record_ids=losers,
            rule_applied="longest_non_truncated_title_cased",
            rationale="Configured strategy 'longest_non_truncated': longest non-abbreviated value.",
        )

    return rule


def _strategy_most_recently_updated(golden_field: str, params: dict) -> Callable[[list[pd.Series]], SurvivorshipDecision]:
    value_field = params.get("value_field", VALUE_FIELD_BY_GOLDEN_FIELD.get(golden_field, golden_field))

    def rule(records: list[pd.Series]) -> SurvivorshipDecision:
        value, winner_id, losers = _most_recently_updated(records, value_field)
        return SurvivorshipDecision(
            field=golden_field,
            winning_value=value,
            winning_record_id=winner_id,
            losing_record_ids=losers,
            rule_applied="most_recently_updated",
            rationale=f"Configured strategy 'most_recently_updated' on field '{value_field}'.",
        )

    return rule


def _strategy_source_priority(golden_field: str, params: dict) -> Callable[[list[pd.Series]], SurvivorshipDecision]:
    """Winner = highest-priority source (per `params['priority']`, highest
    first) among records that have a non-null value; ties within the same
    source broken by most-recently-updated.

    Records without a `source` column (the real CRM-only dataset) are
    treated as a single implicit source named `params.get('default_source',
    'CRM')` -- the exact single-candidate degenerate case
    `mdm/survivorship/rules.py` documents as why its hardcoded fallback
    exists.
    """
    value_field = params.get("value_field", VALUE_FIELD_BY_GOLDEN_FIELD.get(golden_field, golden_field))
    priority: list[str] = params.get("priority", [])
    default_source = params.get("default_source", "CRM")

    def rule(records: list[pd.Series]) -> SurvivorshipDecision:
        def source_of(r: pd.Series) -> str:
            s = r.get("source") if hasattr(r, "get") else None
            return s if (s is not None and str(s).strip()) else default_source

        with_values = [r for r in records if r.get(value_field) is not None and str(r.get(value_field)).strip()]
        pool = with_values or records

        def rank(r: pd.Series) -> int:
            src = source_of(r)
            return priority.index(src) if src in priority else len(priority)

        best_rank = min(rank(r) for r in pool)
        tied = [r for r in pool if rank(r) == best_rank]
        winner = sorted(tied, key=_updated_at_sort_key, reverse=True)[0]
        losers = [r["crm_customer_id"] for r in records if r["crm_customer_id"] != winner["crm_customer_id"]]
        return SurvivorshipDecision(
            field=golden_field,
            winning_value=winner.get(value_field),
            winning_record_id=winner["crm_customer_id"],
            losing_record_ids=losers,
            rule_applied="source_priority",
            rationale=f"Configured strategy 'source_priority' {priority} on field '{value_field}' "
            f"(winning source: {source_of(winner)!r}).",
        )

    return rule


_STRATEGY_FACTORIES = {
    "longest_non_truncated": _strategy_longest_non_truncated,
    "most_recently_updated": _strategy_most_recently_updated,
    "source_priority": _strategy_source_priority,
}


def build_rules_from_config(config: dict[str, dict]) -> dict[str, Callable[[list[pd.Series]], SurvivorshipDecision]]:
    """Builds a `mdm/survivorship/rules.py::SURVIVORSHIP_RULES`-compatible
    dict (field -> rule function) from a loaded config mapping."""
    rules = {}
    for field, spec in config.items():
        strategy = spec["strategy"]
        params = spec.get("params", {})
        factory = _STRATEGY_FACTORIES.get(strategy)
        if factory is None:
            raise ValueError(f"Unknown survivorship strategy {strategy!r} for field {field!r}")
        rules[field] = factory(field, params)
    return rules
