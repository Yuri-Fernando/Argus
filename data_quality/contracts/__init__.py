"""Data contracts for every Silver dataset (ARCHITECTURE.md gap closure —
`IMPROVEMENTS_AND_RESEARCH.md` backlog item 3 / Auditoria §3): a
declarative schema + SLA + owner per dataset, validated against the real
produced schema. A broken contract is a *visible* failure — a raised
`ContractViolationError` — not a silently-passing pipeline.

Distinct from `data_quality/expectations/` (DQ rules about row *content*:
null rates, format, referential integrity) — a contract is about the
dataset's *shape and commitments* (which columns exist, their types, who
owns it, how fresh/large it must be). A dataset can pass every DQ rule
and still violate its contract (e.g. a column was silently renamed, or the
owning team's SLA promise of "at least 100 rows" broke because upstream
ingestion failed).
"""
from __future__ import annotations

from data_quality.contracts.loader import load_contract, load_all_contracts
from data_quality.contracts.validator import (
    ContractResult,
    ContractViolation,
    ContractViolationError,
    validate_contract,
    validate_or_raise,
)

__all__ = [
    "load_contract",
    "load_all_contracts",
    "ContractResult",
    "ContractViolation",
    "ContractViolationError",
    "validate_contract",
    "validate_or_raise",
]
