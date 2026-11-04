"""Cenário financeiro sintético ponta a ponta + reprodutibilidade do relatório versionado."""
import json
from pathlib import Path

import pytest

from governance.control_plane import scenario

REPORTS = Path(scenario.__file__).parent / "reports"


@pytest.fixture(scope="module")
def result():
    return scenario.run_scenario()


def test_thirteen_steps_each_with_controls_and_evidence(result):
    assert [s["step"] for s in result["steps"]] == list(range(1, 14))
    assert all(s["controls"] and s["evidence"] and s["result"] for s in result["steps"])


def test_catalog_flow_pending_to_governed(result):
    s1, s2, s3 = result["steps"][:3]
    assert s1["evidence"]["missing"] == ["data_steward", "classification"]
    assert s2["evidence"]["still_missing"] == ["classification"] and s3["evidence"]["state"] == "GOVERNED"


def test_quality_failure_becomes_incident_with_impact_and_updates_compliance(result):
    s6, s7, s8 = result["steps"][5:8]
    assert all(s6["evidence"]["observations"].values()) and s6["evidence"]["sli"]["value"] == 1.0
    assert {v["rule"] for v in s7["evidence"]["violations"]} == {"contract", "completeness", "uniqueness", "freshness"}
    main = s8["evidence"]["incident_main"]
    assert main["owner"] == "finance-data@argus" and main["steward"] == "carla.steward"
    assert {"payments_settlement", "risk"} <= set(main["downstream"])          # dependências downstream
    assert s8["evidence"]["sli_after"]["status"] == "VIOLATED" and s8["evidence"]["escalated"]
    imp = s8["evidence"]["column_change_impact"]
    assert imp["levels"]["payments_settlement"] == "likely" and "risk" in imp["data_products"]
    assert "credit-risk-scorer" in imp["ai_systems"] and "silver_build.payment_finance" in imp["processes"]


def test_unauthorized_access_blocked_and_authorized_access_recorded(result):
    s9, s10 = result["steps"][8:10]
    e = s9["evidence"]
    assert not e["analyst_direct_read"]["allowed"] and "NOT_ALLOWED" in e["wrong_approver"]
    assert e["agent_approve"]["via"] == "agent_denied_action" and e["forged_context"]["via"] == "invalid_context"
    assert s10["evidence"]["allowed_while_valid"]["allowed"] and s10["evidence"]["expired"] == [s10["evidence"]["grant"]]
    assert not s10["evidence"]["after_expiry"]["allowed"]


def test_cost_and_ai_steps(result):
    s11, s12 = result["steps"][10:12]
    assert s11["evidence"]["reconciliation"]["balanced"] and "payments_settlement" in s11["evidence"]["by_data_product"]
    assert "NOT_ALLOWED" not in s12["evidence"]["issues"] and s12["evidence"]["status"] == "PENDING"
    assert "agente" in s12["evidence"]["agent_approval"] or "agentes" in s12["evidence"]["agent_approval"]
    assert "payments_settlement" in s12["evidence"]["consumes"]


def test_controls_acted_and_audit_chain_intact(result):
    c = result["controls_that_acted"]
    assert c["deny_by_default"] >= 1 and c["agent_denied_action"] >= 1 and c["invalid_context"] == 1
    assert c["grants_expired"] == 1 and c["incidents_detected"] == 4 and c["incidents_escalated"] >= 1
    assert result["audit"]["ok"] and result["audit"]["events"] > 30
    assert result["authorization_decisions"]["deny"] >= 6


def test_no_sensitive_data_in_report(result):
    text = json.dumps(result, ensure_ascii=False)
    import re
    for leak in ("PAY-0", "@corp", "Bearer", "password", "sbp_"):
        assert leak not in text
    assert not re.search(r"sk-[A-Za-z0-9]{8,}", text) and not re.search(r"\d{3}\.\d{3}\.\d{3}-\d{2}", text)


def test_run_is_deterministic():
    a, b = scenario.run_scenario(), scenario.run_scenario()
    assert a == b and a["audit"]["head"] == b["audit"]["head"]


def test_committed_report_matches_a_fresh_run(result):
    """O relatório versionado é evidência reproduzível: se divergir, regenere com `argus-gov demo`."""
    committed = REPORTS / "demo_audit_report.json"
    if not committed.exists():
        pytest.skip("relatório ainda não gerado")
    assert json.loads(committed.read_text(encoding="utf-8")) == json.loads(
        json.dumps(result, sort_keys=True, ensure_ascii=False))
    assert (REPORTS / "demo_audit_report.md").read_text(encoding="utf-8") == scenario.render_markdown(result)


def test_scenario_state_can_be_persisted_for_dashboard(tmp_path):
    db = tmp_path / "demo.db"
    scenario.run_scenario(db)
    from governance.control_plane.app import ControlPlane
    cp = ControlPlane(db)
    assert cp.audit.verify()["ok"] and cp.incidents.list() and cp.catalog.get("payments_settlement")
    cp.close()
