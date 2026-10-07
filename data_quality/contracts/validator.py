"""Validates a real Silver DataFrame against its declarative `DataContract`.

"Quebra o contrato = falha visível, não silenciosa": any BREAKING
violation (missing column, incompatible type change, SLA breach) raises
`ContractViolationError` from `validate_or_raise()` — the caller
(`lakehouse/run_pipeline.py`) does not get to quietly continue past it.
A new, unexpected column is a WARNING, not breaking — same "forward
compatible" stance as `lakehouse/schema_registry` (a producer adding a
column is drift to log, not a reason to stop the world).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from data_quality.contracts.loader import DataContract

Severity = str  # "breaking" | "warning"


@dataclass
class ContractViolation:
    severity: Severity
    field: str
    message: str


@dataclass
class ContractResult:
    dataset: str
    violations: list[ContractViolation] = field(default_factory=list)

    @property
    def breaking(self) -> list[ContractViolation]:
        return [v for v in self.violations if v.severity == "breaking"]

    @property
    def warnings(self) -> list[ContractViolation]:
        return [v for v in self.violations if v.severity == "warning"]

    @property
    def passed(self) -> bool:
        return not self.breaking


class ContractViolationError(Exception):
    def __init__(self, result: ContractResult):
        self.result = result
        messages = "; ".join(f"[{v.field}] {v.message}" for v in result.breaking)
        super().__init__(f"Data contract breached for '{result.dataset}': {messages}")


_FAMILY_PREFIXES = {
    "string": ("string", "object"),
    "datetime": ("datetime64",),
    "int": ("int", "Int"),
    "float": ("float",),
    "bool": ("bool",),
}


def _family(dtype_str: str) -> str:
    for family, prefixes in _FAMILY_PREFIXES.items():
        if any(dtype_str.startswith(p) for p in prefixes):
            return family
    return "other"


def validate_contract(contract: DataContract, df: pd.DataFrame) -> ContractResult:
    result = ContractResult(dataset=contract.dataset)

    # 1. Schema: every contracted column must exist, with a compatible type family.
    for column, expected_dtype in contract.schema.items():
        if column not in df.columns:
            result.violations.append(ContractViolation(
                severity="breaking", field=column,
                message=f"column declared in contract (type {expected_dtype}) is missing from the dataset",
            ))
            continue
        actual_dtype = str(df[column].dtype)
        expected_family = _family(expected_dtype)
        actual_family = _family(actual_dtype)
        if expected_family != "other" and actual_family != expected_family:
            result.violations.append(ContractViolation(
                severity="breaking", field=column,
                message=f"expected type family '{expected_family}' ({expected_dtype}), got '{actual_family}' ({actual_dtype})",
            ))

    # 2. Unexpected new columns -- non-breaking, same stance as schema evolution.
    extra = sorted(set(df.columns) - set(contract.schema))
    for column in extra:
        result.violations.append(ContractViolation(
            severity="warning", field=column,
            message="column present in the dataset but not declared in the contract",
        ))

    # 3. SLA: min_rows.
    if contract.min_rows and len(df) < contract.min_rows:
        result.violations.append(ContractViolation(
            severity="breaking", field="<dataset>",
            message=f"SLA min_rows={contract.min_rows} breached: dataset has {len(df)} rows",
        ))

    # 4. SLA: max_null_rate per column.
    for column, max_rate in contract.max_null_rate.items():
        if column not in df.columns or len(df) == 0:
            continue
        actual_rate = float(df[column].isna().mean())
        if actual_rate > max_rate:
            result.violations.append(ContractViolation(
                severity="breaking", field=column,
                message=f"SLA max_null_rate={max_rate:.4f} breached: actual null rate is {actual_rate:.4f}",
            ))

    # 5. SLA: freshness (only checked when the contract actually declares it --
    # the synthetic datasets in this repo have a fixed generation date, so
    # freshness is opt-in per contract, not assumed for every dataset).
    if contract.freshness_column and contract.freshness_max_hours is not None:
        col = contract.freshness_column
        if col in df.columns and len(df) > 0:
            max_ts = pd.to_datetime(df[col], errors="coerce").max()
            if pd.notna(max_ts):
                age_hours = (pd.Timestamp.now(tz=max_ts.tz) - max_ts).total_seconds() / 3600.0 \
                    if max_ts.tzinfo else (pd.Timestamp.now() - max_ts).total_seconds() / 3600.0
                if age_hours > contract.freshness_max_hours:
                    result.violations.append(ContractViolation(
                        severity="breaking", field=col,
                        message=f"SLA freshness_max_hours={contract.freshness_max_hours} breached: "
                                f"most recent {col} is {age_hours:.1f}h old",
                    ))

    return result


def validate_or_raise(contract: DataContract, df: pd.DataFrame) -> ContractResult:
    result = validate_contract(contract, df)
    if not result.passed:
        raise ContractViolationError(result)
    return result
