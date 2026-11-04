"""Lineage + impacto, FinOps/showback e inventário de IA."""
import json
from decimal import Decimal

import pytest

from governance.control_plane.ai_inventory.inventory import AIInventory, AISystem, JsonAIInventoryAdapter
from governance.control_plane.domain import Asset, AssetType, Provenance
from governance.control_plane.finops.showback import ShowbackReport, SyntheticBillingSource, UsageRecord, load_policy
from governance.control_plane.lineage.graph import LineageGraph, load_events_jsonl, load_events_sqlite


def _event(job, ins, outs, typ="COMPLETE", run="r1"):
    return {"eventType": typ, "run": {"runId": run, "facets": {}}, "job": {"namespace": "n", "name": job},
            "inputs": [{"name": i} for i in ins], "outputs": [{"name": o} for o in outs]}


def _asset(aid, cols=(), upstream=(), kind=AssetType.TABLE, owner="t"):
    return Asset(aid, aid, asset_type=kind, data_owner=owner, columns=tuple((c, "string") for c in cols),
                 upstream=tuple(upstream))


# ------------------------------------------------------------------ lineage
def test_observed_edges_come_from_openlineage_events():
    g = LineageGraph().add_openlineage_events([
        _event("silver_build.x", ["bronze.x"], ["silver.x"]),
        _event("failed_job", [], [], typ="FAIL", run="r9")])
    e = g.edges[("bronze.x", "silver.x")]
    assert e.provenance is Provenance.OBSERVED and e.jobs == ("silver_build.x",) and e.run_ids == ("r1",)
    assert g.failed_jobs == {"failed_job": "r9"}


def test_provenance_observed_declared_unknown_are_distinguished():
    g = LineageGraph().add_openlineage_events([_event("j", ["bronze.a"], ["silver.a"])])
    g.add_assets([_asset("silver.a", ["id"]), _asset("prod", ["id"], upstream=["silver.a", "ghost.table"],
                                                      kind=AssetType.DATA_PRODUCT),
                  Asset("ghost.table", "ghost.table", asset_type=AssetType.REFERENCE)])
    assert g.edges[("silver.a", "prod")].provenance is Provenance.DECLARED
    assert g.edges[("ghost.table", "prod")].provenance is Provenance.UNKNOWN      # sem evidência de existência
    assert g.edges[("bronze.a", "silver.a")].provenance is Provenance.OBSERVED


def test_upstream_and_downstream_queries():
    g = LineageGraph().add_openlineage_events([_event("j1", ["b"], ["s"]), _event("j2", ["s"], ["g"])])
    assert g.downstream("b") == ["s", "g"] and g.upstream("g") == ["s", "b"]
    assert g.downstream("g") == []


def test_cycles_do_not_loop_forever():
    g = LineageGraph().add_openlineage_events([_event("j1", ["a"], ["b"]), _event("j2", ["b"], ["a"])])
    assert g.downstream("a") == ["b"]


def test_column_change_impact_levels_and_consumers():
    g = LineageGraph().add_openlineage_events([_event("silver_build.pay", ["bronze.pay"], ["silver.pay"])])
    g.add_assets([_asset("silver.pay", ["id", "net_amount"]),
                  _asset("pay_product", ["id", "net_amount"], ["silver.pay"], AssetType.DATA_PRODUCT),
                  _asset("risk", ["id", "score"], ["pay_product"], AssetType.DATA_PRODUCT)])
    g.add_ai_consumers({"risk": ["credit-risk-scorer"]})
    out = g.impact_of_column_change("silver.pay", "net_amount")
    levels = {i["asset_id"]: i["level"] for i in out["impacted"]}
    assert levels == {"pay_product": "likely", "risk": "possible"}      # coluna só existe no 1º consumidor
    assert out["data_products"] == ["pay_product", "risk"]
    assert out["ai_systems"] == ["credit-risk-scorer"] and "silver_build.pay" in out["processes"]
    assert out["column_known_in_source"] and out["impacted"][0]["weakest_provenance"] == "declared"


def test_unknown_column_still_reports_table_level_impact_honestly():
    g = LineageGraph().add_assets([_asset("a", ["x"]), _asset("b", ["x"], ["a"], AssetType.DATA_PRODUCT)])
    out = g.impact_of_column_change("a", "coluna_inexistente")
    assert not out["column_known_in_source"] and out["impacted"][0]["level"] == "possible"
    assert "dependência de tabela" in out["note"]


def test_quality_alert_propagates_to_consumers_with_owners():
    g = LineageGraph().add_assets([_asset("a"), Asset("b", "b", asset_type=AssetType.DATA_PRODUCT, data_owner="team-b",
                                                      data_steward="s", upstream=("a",))])
    alert = g.propagate_alert("a")
    assert alert["notify"] == {"b": {"data_owner": "team-b", "data_steward": "s"}}


def test_coverage_counts_only_catalogued_assets():
    g = LineageGraph().add_openlineage_events([_event("j", ["bronze.a"], ["silver.a"])])
    g.add_assets([_asset("silver.a"), _asset("lonely"), Asset("ref", "ref", asset_type=AssetType.REFERENCE)])
    c = g.coverage()
    assert c["catalogued_assets"] == 2 and c["with_any_lineage"] == 1 and c["with_observed_lineage"] == 1
    assert "flowchart" in g.to_mermaid() and "observed" in g.to_mermaid()


def test_indexer_reads_real_emitter_persistence(tmp_path):
    from lakehouse.lineage import Dataset, LineageEmitter
    db, jsonl = tmp_path / "l.db", tmp_path / "e.jsonl"
    em = LineageEmitter(db, jsonl)
    run = em.start_run("silver_build.t", inputs=[Dataset(name="bronze.t")])
    em.complete_run(run, "silver_build.t", inputs=[Dataset(name="bronze.t")], outputs=[Dataset(name="silver.t")])
    em.close()
    for events in (load_events_sqlite(db), load_events_jsonl(jsonl)):
        g = LineageGraph().add_openlineage_events(events)
        assert g.edges[("bronze.t", "silver.t")].provenance is Provenance.OBSERVED


def test_control_plane_graph_reuses_catalog_contracts_and_events(cp):
    cp.lineage_events = [_event("silver_build.payment_finance", ["bronze.payment_finance"], ["silver.payment_finance"])]
    g = cp.build_graph()
    assert ("bronze.payment_finance", "silver.payment_finance") in g.edges
    assert g.edges[("customer-360", "churn-scores")].provenance is Provenance.DECLARED
    assert g.edges[("bronze.orders", "revenue")].provenance is Provenance.UNKNOWN   # citado, sem contrato nem evento


# ------------------------------------------------------------------ FinOps
def test_cost_reconciliation_is_exact_and_deterministic():
    r1 = ShowbackReport(SyntheticBillingSource()).monthly("2026-10")
    r2 = ShowbackReport(SyntheticBillingSource()).monthly("2026-10")
    assert r1 == r2
    rec = r1["reconciliation"]
    assert rec["balanced"] and Decimal(rec["total"]) == Decimal(rec["allocated"]) + Decimal(rec["unallocated"])
    kinds = r1["totals_by_kind"]
    assert Decimal(kinds["observed"]) + Decimal(kinds["estimated"]) + Decimal(kinds["shared"]) == Decimal(r1["total_usd"])


def test_cost_kinds_are_never_mixed_and_estimates_are_labelled():
    r = ShowbackReport(SyntheticBillingSource()).monthly("2026-10")
    assert set(r["totals_by_kind"]) == {"observed", "estimated", "shared"}
    assert "SINTÉTICOS" in r["disclaimer"] and "Nada aqui é gasto real" in r["disclaimer"]
    d = r["by_domain"]["payments"]
    assert {"observed", "estimated", "shared_allocated", "total"} <= set(d)
    assert r["unallocated"]["estimated"] != "0.0000"        # notebook ad hoc sem domínio => não alocado


def test_shared_allocation_proportional_and_unallocated_without_base():
    policy = load_policy()
    policy["workloads"] = [w for w in policy["workloads"] if w["id"] == "w-shared-cluster"]
    only_shared = ShowbackReport(SyntheticBillingSource(policy), policy).monthly("2026-10")
    assert only_shared["by_domain"] == {} and only_shared["unallocated"]["shared_without_base"] != "0.0000"
    assert only_shared["reconciliation"]["balanced"]

    class Two:
        name = "t"

        def usage(self, month):
            mk = lambda d, c: UsageRecord("w", "j", d, None, "prod", "p", "2026-10-01", Decimal(1), Decimal(c),  # noqa: E731
                                          "estimated" if d else "shared", "t")
            return [mk("a", "30.0000"), mk("b", "10.0000"), mk(None, "10.0000")]

    r = ShowbackReport(Two(), policy).monthly("2026-10")
    assert r["by_domain"]["a"]["shared_allocated"] == "7.5000" and r["by_domain"]["b"]["shared_allocated"] == "2.5000"
    assert r["reconciliation"]["balanced"]


def test_rounding_residue_keeps_total_exact():
    policy = load_policy()

    class Odd:
        name = "t"

        def usage(self, month):
            mk = lambda d, c, k: UsageRecord("w", "j", d, None, "prod", "p", "2026-10-01", Decimal(1),  # noqa: E731
                                             Decimal(c), k, "t")
            return [mk("a", "1.0000", "estimated"), mk("b", "1.0000", "estimated"),
                    mk("c", "1.0000", "estimated"), mk(None, "1.0000", "shared")]

    assert ShowbackReport(Odd(), policy).monthly("2026-10")["reconciliation"]["balanced"]


def test_budget_alerts_and_opportunities_never_invent_savings():
    r = ShowbackReport(SyntheticBillingSource()).monthly("2026-10")
    assert any(a["domain"] == "customer" and a["level"] == "BREACH" and "não é fatura real" in a["note"]
               for a in r["budget_alerts"])
    signals = {o["signal"] for o in r["optimization_opportunities"]}
    assert {"dominant_cost_driver", "unallocated_cost", "non_prod_high_frequency"} <= signals
    assert "saving" not in json.dumps(r).lower() and "economia" not in json.dumps(r["optimization_opportunities"]).lower()
    assert r["top_workloads"][0]["cost_usd"] >= r["top_workloads"][1]["cost_usd"]


def test_frequency_signal_fires_only_when_runs_exceed_freshness_need():
    policy = load_policy()
    base = ShowbackReport(SyntheticBillingSource(policy), policy).monthly("2026-10")
    assert "run_frequency_vs_freshness" not in {o["signal"] for o in base["optimization_opportunities"]}
    for w in policy["workloads"]:
        if w["id"] == "w-revenue-agg":
            w["runs_per_month"] = 3000          # frescor de 60 min => ~720 execuções bastariam
    r = ShowbackReport(SyntheticBillingSource(policy), policy).monthly("2026-10")
    hit = [o for o in r["optimization_opportunities"] if o["signal"] == "run_frequency_vs_freshness"]
    assert hit and hit[0]["workload"] == "w-revenue-agg" and "$" not in hit[0]["detail"]


# ------------------------------------------------------------------ inventário de IA
def test_ai_inventory_covers_required_fields_and_findings(cp):
    findings = {r["system_id"]: {i["code"] for i in r["issues"]} for r in cp.ai.review()}
    assert findings["churn-model"] == set()
    assert "UNKNOWN_DATASET" in findings["credit-risk-scorer"]            # payments_settlement ainda não catalogado
    assert "NO_MONITORING_EVIDENCE" in findings["credit-risk-scorer"]
    assert {"REVIEW_OVERDUE", "DECLARED_CLASSIFICATION_BELOW_ACTUAL"} <= findings["fiscal-discrepancy-agent"]
    s = next(x for x in cp.ai.systems() if x.system_id == "support-rag-assistant")
    assert s.generative["leakage_controls"] and s.generative["prompt_retention_days"] == 30
    assert s.generative["authorized_tools"] and s.generative["human_approval_process"]


def test_generative_system_requires_generative_controls(cp):
    base = next(x for x in cp.ai.systems() if x.system_id == "support-rag-assistant").to_dict()
    base["generative"] = {"model": "m"}
    codes = {i.code for i in cp.ai.validate(AISystem.from_dict(base))}
    assert {"GEN_MISSING_PROVIDER", "GEN_MISSING_LEAKAGE_CONTROLS", "GEN_MISSING_HUMAN_APPROVAL_PROCESS"} <= codes


def test_only_humans_with_ai_approve_decide(cp, who):
    with pytest.raises(PermissionError):
        cp.ai.decide(who("ana.analista"), "churn-model", True, "n")
    with pytest.raises(PermissionError):
        cp.ai.decide(cp.auth.issue_agent("agente.copiloto", "diego.owner"), "churn-model", True, "n")
    assert cp.ai.decide(who("diego.owner"), "churn-model", True, "revisão ok")["status"] == "APPROVED"
    assert cp.ai.effective_status(next(s for s in cp.ai.systems() if s.system_id == "churn-model")) == "APPROVED"
    assert cp.audit.events(action="ai.decision")


def test_approval_is_blocked_by_validation_errors(cp, who):
    with pytest.raises(ValueError, match="UNKNOWN_DATASET"):
        cp.ai.decide(who("diego.owner"), "credit-risk-scorer", True, "tentativa")
    assert cp.ai.decide(who("diego.owner"), "credit-risk-scorer", False, "rejeitado: ativo não catalogado")["status"] == "REJECTED"


def test_ai_consumers_feed_lineage_impact(cp):
    cp.lineage_events = []
    out = cp.build_graph().impact_of_column_change("customer-360", "customer_id")
    assert "churn-model" in out["ai_systems"]


def test_external_inventory_is_imported_by_contract_not_code(cp, tmp_path):
    ext = {"systems": [{"system_id": "ext-model", "version": "1", "system_type": "predictive", "purpose": "p",
                        "technical_owner": "marcos.ml", "business_owner": "diego.owner",
                        "source_datasets": ["customer-360"], "risk_class": "minimal", "review_date": "2027-01-01"}]}
    path = tmp_path / "aegis.json"
    path.write_text(json.dumps(ext), encoding="utf-8")
    assert cp.ai.import_from(JsonAIInventoryAdapter(path, "aegisllm-export")) == 1
    assert cp.ai.import_from(JsonAIInventoryAdapter(path)) == 0          # idempotente
    assert "ext-model" in [s.system_id for s in cp.ai.systems()]
    assert isinstance(cp.ai, AIInventory)
