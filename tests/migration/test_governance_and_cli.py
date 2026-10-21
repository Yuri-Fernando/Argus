import json

import pytest

from migration.teradata import cli
from migration.teradata.governance import generate, mask_value
from migration.teradata.optimization import ColumnProfile, advise


def test_governance_sql(contract):
    sql = generate(contract, "argus_dev", "legacy", region_access={"sp_team": ["SP"]})
    assert "SET TAGS ('pii' = 'email')" in sql and "SET MASK argus_dev.legacy.mask_email" in sql
    assert "SET ROW FILTER" in sql and "'SP'" in sql and "customer_email" in sql
    assert "sem GRANT" in sql


def test_governance_rejects_injection(contract):
    with pytest.raises(ValueError):
        generate(contract, "cat; DROP", "s")
    with pytest.raises(ValueError):
        generate(contract, "c", "s", region_access={"g": ["SP'); --"]})


def test_mask_behaviour():
    assert mask_value("ana@corp.com", "email", False) == "***@corp.com"
    assert mask_value("ana@corp.com", "email", True) == "ana@corp.com"
    assert mask_value(None, "email", False) is None


def test_optimization_advice_rules():
    cols = [ColumnProfile("order_id", 10**7, used_in_joins=True, top_value_share=0.3)]
    recs = {r["rule"] for r in advise(10**9, 5 * 2**40, cols)["recommendations"]}
    assert {"liquid_clustering", "skew", "aqe", "photon"} <= recs
    assert advise(100, 1000, cols)["recommendations"][0]["rule"] == "small_table"


def test_cli_exit_codes(tmp_path, capsys):
    assert cli.main(["demo", "--output", str(tmp_path / "d")]) == 0
    assert cli.main(["demo", "--scenario", "late", "--output", str(tmp_path / "l")]) == 0
    assert cli.main(["convert", "--output", str(tmp_path / "c")]) == 3   # há itens bloqueados
    assert cli.main(["inventory", "--output", str(tmp_path / "r")]) == 0
    assert (tmp_path / "r" / "objects.csv").exists()
    assert (tmp_path / "r" / "assessment.html").exists()
    assert cli.main(["execute", str(tmp_path / "nope")]) == 4
    capsys.readouterr()
    manifest = tmp_path / "d" / "source" / "cdc" / "0001-cdc" / "_manifest.json"
    assert cli.main(["validate", str(manifest)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["duplicate_rows"] == 1 and out["quarantined"] == 0


def test_validate_reports_quarantine_exit_2(tmp_path):
    assert cli.main(["demo", "--scenario", "dirty", "--output", str(tmp_path)]) == 0
    manifest = tmp_path / "source" / "cdc" / "0003-cdc" / "_manifest.json"
    assert cli.main(["validate", str(manifest)]) == 2
