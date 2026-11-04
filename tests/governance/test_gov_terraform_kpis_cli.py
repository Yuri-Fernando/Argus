"""Relatório Terraform x intenção, KPIs (incl. N/A) e CLI."""
import json


from governance.control_plane import cli
from governance.control_plane.access import terraform_diff
from governance.control_plane.app import ControlPlane
from governance.control_plane.catalog.local import LocalCatalogProvider
from governance.control_plane.clock import FixedClock

TF = '''
resource "databricks_group" "readers" { display_name = "readers" }
resource "databricks_group" "writers" { display_name = "writers" }
resource "databricks_grants" "cat" {
  catalog = var.catalog_name
  grant {
    principal  = databricks_group.readers.display_name
    privileges = ["USE_CATALOG", "USE_SCHEMA", "SELECT"]
  }
  grant {
    principal  = databricks_group.writers.display_name
    privileges = ["USE_CATALOG", "MODIFY"]
  }
}
'''


def _policy(tmp_path, groups):
    import yaml
    path = tmp_path / "rbac.yaml"
    path.write_text(yaml.safe_dump({"unity_catalog_intent": {
        "catalog": "c", "schemas": ["bronze", "gold"], "groups": groups}}), encoding="utf-8")
    return path


def test_terraform_parser_resolves_group_names(tmp_path):
    (tmp_path / "main.tf").write_text(TF, encoding="utf-8")
    declared = terraform_diff.parse_declared(tmp_path)
    assert {d["principal"] for d in declared} == {"readers", "writers"} and declared[0]["securable"] == "catalog"


def test_diff_flags_excess_via_catalog_inheritance_and_missing(tmp_path):
    (tmp_path / "main.tf").write_text(TF, encoding="utf-8")
    intent = _policy(tmp_path, {"readers": {"catalog": ["USE_CATALOG"], "schemas": {"gold": ["USE_SCHEMA", "SELECT"]}},
                                "writers": {"catalog": ["USE_CATALOG"], "schemas": {"gold": ["MODIFY"]}},
                                "auditors": {"catalog": ["USE_CATALOG"]}})
    d = terraform_diff.diff(tmp_path, intent)
    assert d["excess_by_group"]["readers"]["schemas_beyond_intent"] == ["bronze"]     # SELECT herdado de catálogo
    assert d["excess_by_group"]["writers"]["schemas_beyond_intent"] == ["bronze"]
    assert d["intended_groups_without_terraform_group"] == ["auditors"] and not d["aligned"]
    assert "terraform apply" in d["disclaimer"]


def test_diff_aligned_when_declared_equals_intent(tmp_path):
    (tmp_path / "main.tf").write_text(TF.replace('"USE_CATALOG", "USE_SCHEMA", "SELECT"', '"USE_CATALOG"')
                                      .replace('"USE_CATALOG", "MODIFY"', '"USE_CATALOG"'), encoding="utf-8")
    intent = _policy(tmp_path, {"readers": {"catalog": ["USE_CATALOG"]}, "writers": {"catalog": ["USE_CATALOG"]}})
    assert terraform_diff.diff(tmp_path, intent)["aligned"]


def test_real_repo_terraform_diverges_from_documented_intent():
    d = terraform_diff.diff()
    assert d["status"] == "COMPUTED_FROM_IAC_ONLY" and not d["aligned"]
    analysts = d["excess_by_group"]["data-analysts"]                 # doc: só Gold; Terraform: catálogo inteiro
    assert {"bronze", "silver"} <= set(analysts["schemas_beyond_intent"])
    assert any(g["group"] == "data-analysts" for g in d["catalog_level_grants_inheriting_all_schemas"])


# ------------------------------------------------------------------ KPIs
def test_kpis_are_na_without_data_and_never_fabricated(tmp_path):
    empty = tmp_path / "empty"
    (empty / "data_quality" / "contracts" / "definitions").mkdir(parents=True)   # catálogo vazio, porém disponível
    plane = ControlPlane(":memory:", clock=FixedClock(), provider=LocalCatalogProvider(root=empty),
                         signing_key=b"k" * 32)
    kpis = {k.kpi_id: k for k in plane.kpis()}
    for kid in ("owner_coverage", "steward_coverage", "classification_coverage", "contract_coverage",
                "lineage_coverage", "open_incidents", "mttr", "sla_violations", "access_attention",
                "cost_per_data_product", "ai_inventory_coverage"):
        assert kpis[kid].status == "N/A" and kpis[kid].value == "N/A", kid
    plane.close()


def test_kpis_define_numerator_denominator_window_source(cp):
    for k in cp.kpis("2026-10"):
        assert k.name and k.window and k.source
        if k.status == "OK" and k.unit == "%":
            assert k.denominator and 0 <= k.value <= 100 and k.numerator <= k.denominator


def test_kpi_values_match_catalog_reality(cp):
    k = {x.kpi_id: x for x in cp.kpis("2026-10")}
    cov = cp.catalog.coverage()
    assert (k["owner_coverage"].numerator, k["owner_coverage"].denominator) == (cov["with_owner"], cov["total"])
    assert k["steward_coverage"].numerator == cov["with_steward"]
    assert k["ai_review_overdue"].numerator == 1                      # fiscal-discrepancy-agent vencido
    assert k["cost_per_data_product"].status == "OK" and "sint" in k["cost_per_data_product"].unit.lower()


# ------------------------------------------------------------------ CLI
def test_cli_commands_and_exit_codes(tmp_path, capsys):
    db = tmp_path / "cp.db"
    assert cli.main(["--db", str(db), "provider-status"]) == 0
    assert cli.main(["--db", str(db), "catalog", "pending"]) == 0
    assert cli.main(["--db", str(db), "catalog", "show", "silver.payment_finance"]) == 0
    assert cli.main(["--db", str(db), "catalog", "show", "nao_existe"]) == 4
    assert cli.main(["--db", str(db), "--provider", "unity", "catalog", "list"]) == 3   # indisponível != vazio
    assert cli.main(["--db", str(db), "terraform-diff"]) == 2                          # fora da intenção
    assert cli.main(["--db", str(db), "audit-verify"]) == 0
    capsys.readouterr()
    assert cli.main(["--db", str(db), "finops", "2026-10"]) == 0
    assert json.loads(capsys.readouterr().out)["reconciliation"]["balanced"] is True


def test_cli_demo_writes_reports(tmp_path, capsys):
    assert cli.main(["demo", "--out", str(tmp_path)]) == 0
    assert (tmp_path / "demo_audit_report.md").exists() and (tmp_path / "demo_audit_report.json").exists()
    assert json.loads(capsys.readouterr().out)["audit"]["ok"] is True
