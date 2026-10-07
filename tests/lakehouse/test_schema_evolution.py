"""Schema evolution gap closure (Auditoria... §3): a declared column going
missing, a brand-new column appearing, or a column's type changing must be
detected, versioned, and must NOT crash the pipeline.

No mocks of the core logic: real `SchemaRegistry` over a throwaway SQLite
file, and real `lakehouse.silver.common.enforce_schema` calls with
deliberately drifted DataFrames.
"""
from __future__ import annotations

import pandas as pd
import pytest

from lakehouse.schema_registry.registry import SchemaRegistry
from lakehouse.silver.common import enforce_schema


@pytest.fixture
def registry(tmp_path):
    return SchemaRegistry(db_path=tmp_path / "schema_registry.db")


def test_first_registration_is_version_one_with_no_drift(registry):
    diff = registry.register_observed_schema("widget", {"id": "string", "qty": "int64"})
    assert diff.is_new_table is True
    assert diff.version == 1
    assert diff.has_drift is False


def test_identical_schema_registers_no_new_version(registry):
    schema = {"id": "string", "qty": "int64"}
    registry.register_observed_schema("widget", schema)
    diff2 = registry.register_observed_schema("widget", dict(schema))
    assert diff2.is_new_table is False
    assert diff2.has_drift is False
    assert diff2.version == 1  # unchanged -- no new version created
    assert registry.get_latest_schema("widget") == schema


def test_added_column_is_detected_and_versioned(registry):
    registry.register_observed_schema("widget", {"id": "string", "qty": "int64"})
    diff = registry.register_observed_schema("widget", {"id": "string", "qty": "int64", "color": "string"})
    assert diff.added == ["color"]
    assert diff.removed == []
    assert diff.version == 2
    history = registry.get_history("widget")
    assert any(e["event_type"] == "column_added" and e["column_name"] == "color" for e in history)


def test_removed_column_is_detected_and_versioned(registry):
    registry.register_observed_schema("widget", {"id": "string", "qty": "int64", "color": "string"})
    diff = registry.register_observed_schema("widget", {"id": "string", "qty": "int64"})
    assert diff.removed == ["color"]
    assert diff.version == 2
    history = registry.get_history("widget")
    assert any(e["event_type"] == "column_removed" and e["column_name"] == "color" for e in history)


def test_type_change_is_detected_and_versioned(registry):
    registry.register_observed_schema("widget", {"id": "string", "qty": "int64"})
    diff = registry.register_observed_schema("widget", {"id": "string", "qty": "float64"})
    assert diff.type_changed == {"qty": ("int64", "float64")}
    history = registry.get_history("widget")
    assert any(e["event_type"] == "type_changed" and e["column_name"] == "qty" for e in history)


def test_enforce_schema_does_not_crash_on_missing_column():
    """The real regression this closes: `enforce_schema` used to `raise
    ValueError` the instant a declared column was absent -- a source
    dropping/renaming one column used to take the whole Silver build down.
    """
    schema = {"id": "string", "name": "string", "new_required_field": "string"}
    df = pd.DataFrame({"id": ["1", "2"], "name": ["Ana", "Bo"]})

    result = enforce_schema(df, schema)  # must not raise

    assert list(result.columns) == ["id", "name", "new_required_field"]
    assert result["new_required_field"].isna().all()
    assert len(result) == 2


def test_enforce_schema_registers_drift_when_table_name_given(tmp_path, monkeypatch):
    import lakehouse.schema_registry.registry as registry_module

    monkeypatch.setattr(registry_module, "DEFAULT_DB_PATH", tmp_path / "schema_registry.db")
    registry_module.reset_default_registry()

    schema = {"id": "string", "qty": "Int64"}
    df_v1 = pd.DataFrame({"id": pd.array(["1", "2"], dtype="string"), "qty": pd.array([1, 2], dtype="Int64")})
    enforce_schema(df_v1, schema, table_name="widget")

    # A genuinely new column shows up in the next observed batch.
    df_v2 = pd.DataFrame({
        "id": pd.array(["3"], dtype="string"),
        "qty": pd.array([3], dtype="Int64"),
        "discount_pct": pd.array([0.1], dtype="float64"),
    })
    result = enforce_schema(df_v2, schema, table_name="widget")

    # Pipeline kept running and produced a Silver row despite the drift.
    assert len(result) == 1
    # The drift was actually recorded, not just logged and forgotten.
    reg = registry_module.get_default_registry()
    history = reg.get_history("widget")
    assert any(e["event_type"] == "column_added" and e["column_name"] == "discount_pct" for e in history)

    registry_module.reset_default_registry()
