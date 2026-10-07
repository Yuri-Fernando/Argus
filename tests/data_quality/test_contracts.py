"""Data contracts gap closure (IMPROVEMENTS_AND_RESEARCH.md backlog #3 /
Auditoria... §3): a declarative schema+SLA+owner per Silver dataset,
validated against the real schema -- "quebra o contrato = falha visível,
não silenciosa".

No mocks of the core logic: loads the real YAML contracts committed under
`data_quality/contracts/definitions/` and validates them against real (or
deliberately broken) pandas DataFrames.
"""
from __future__ import annotations

import pandas as pd
import pytest

from data_quality.contracts import ContractViolationError, load_all_contracts, load_contract, validate_or_raise
from data_quality.contracts.validator import validate_contract


@pytest.fixture(scope="module")
def crm_contract():
    return load_contract("crm_customer")


def _valid_crm_df(n: int = 10) -> pd.DataFrame:
    return pd.DataFrame({
        "crm_customer_id": pd.array([f"C{i}" for i in range(n)], dtype="string"),
        "name": pd.array([f"Customer {i}" for i in range(n)], dtype="string"),
        "email": pd.array([f"c{i}@example.com" for i in range(n)], dtype="string"),
        "phone": pd.array(["5551234567"] * n, dtype="string"),
        "document_hash": pd.array(["x" * 10] * n, dtype="string"),
        "birth_date": pd.to_datetime(["1990-01-01"] * n),
        "address": pd.array(["Rua X, 1"] * n, dtype="string"),
        "city": pd.array(["Sao Paulo"] * n, dtype="string"),
        "state": pd.array(["SP"] * n, dtype="string"),
        "created_at": pd.to_datetime(["2026-01-01"] * n),
        "updated_at": pd.to_datetime(["2026-01-01"] * n),
    })


def test_all_five_silver_contracts_load_from_yaml():
    contracts = load_all_contracts()
    assert set(contracts) == {
        "crm_customer", "support_ticket", "web_event", "campaign_interaction", "payment_finance",
    }
    assert all(c.owner for c in contracts.values())


def test_valid_dataframe_passes_contract(crm_contract):
    df = _valid_crm_df(n=5000)  # satisfies min_rows: 5000
    result = validate_contract(crm_contract, df)
    assert result.passed, result.breaking


def test_missing_declared_column_is_a_breaking_violation_and_raises(crm_contract):
    df = _valid_crm_df(n=5000).drop(columns=["email"])  # contract says email must exist
    with pytest.raises(ContractViolationError) as exc_info:
        validate_or_raise(crm_contract, df)
    assert "email" in str(exc_info.value)
    assert "email" in [v.field for v in exc_info.value.result.breaking]


def test_type_change_is_a_breaking_violation(crm_contract):
    df = _valid_crm_df(n=5000)
    df["birth_date"] = df["birth_date"].astype(str)  # datetime -> string, incompatible family
    result = validate_contract(crm_contract, df)
    assert not result.passed
    assert any(v.field == "birth_date" for v in result.breaking)


def test_min_rows_sla_breach_is_breaking(crm_contract):
    df = _valid_crm_df(n=10)  # far below min_rows: 5000
    result = validate_contract(crm_contract, df)
    assert not result.passed
    assert any("min_rows" in v.message for v in result.breaking)


def test_max_null_rate_sla_breach_is_breaking(crm_contract):
    df = _valid_crm_df(n=5000)
    df.loc[: int(0.5 * len(df)), "email"] = pd.NA  # 50% null >> contract's 5% ceiling
    result = validate_contract(crm_contract, df)
    assert not result.passed
    assert any(v.field == "email" and "max_null_rate" in v.message for v in result.breaking)


def test_unexpected_new_column_is_a_warning_not_a_breaking_violation(crm_contract):
    df = _valid_crm_df(n=5000)
    df["loyalty_tier"] = "gold"  # genuinely new column the contract doesn't know about
    result = validate_contract(crm_contract, df)
    assert result.passed, result.breaking  # still passes -- forward compatible, same stance as schema evolution
    assert any(v.field == "loyalty_tier" and v.severity == "warning" for v in result.warnings)


def test_real_silver_output_satisfies_its_own_contract_end_to_end():
    """Integration check against whatever Silver output currently exists on
    disk (produced by a real `lakehouse/run_pipeline.py` run) -- proves the
    committed contracts actually match the pipeline's real output, not just
    a hand-crafted fixture."""
    from pathlib import Path

    silver_dir = Path(__file__).resolve().parents[2] / "data" / "lakehouse" / "silver"
    crm_path = silver_dir / "crm_customer.parquet"
    if not crm_path.exists():
        pytest.skip("data/lakehouse/silver/crm_customer.parquet missing — run lakehouse/run_pipeline.py first")

    df = pd.read_parquet(crm_path)
    contract = load_contract("crm_customer")
    result = validate_contract(contract, df)
    assert result.passed, result.breaking
