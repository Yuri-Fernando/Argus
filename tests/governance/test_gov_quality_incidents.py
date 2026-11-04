"""Qualidade operacional (SLA/SLO) e gestão de incidentes, integrados ao validador e ao relatório existentes."""
import json
from pathlib import Path

import pytest

from data_quality.contracts import load_contract
from governance.control_plane.quality.incidents import IncidentError
from governance.control_plane.quality.policy import (
    QualityPolicy, evaluate_dataframe, observations_from_dq_report,
)
from governance.control_plane.scenario import synthetic_payments

DS = "silver.payment_finance"


@pytest.fixture
def contract():
    return load_contract("payment_finance")


def _good(cp, clock, contract):
    return evaluate_dataframe(DS, synthetic_payments(clock.now()), contract, cp.quality_policy, clock.now())


def _bad(cp, clock, contract):
    return evaluate_dataframe(DS, synthetic_payments(clock.now(), defect=True), contract, cp.quality_policy, clock.now())


# ------------------------------------------------------------------ avaliação
def test_clean_load_passes_all_checks(cp, clock, contract):
    obs = _good(cp, clock, contract)
    assert {o.rule for o in obs} == {"contract", "completeness", "uniqueness", "freshness"}
    assert all(o.passed for o in obs)


def test_defective_load_violates_sla_with_severity(cp, clock, contract):
    obs = {o.rule: o for o in _bad(cp, clock, contract)}
    assert not obs["contract"].passed and obs["contract"].severity == "critical"
    assert not obs["completeness"].passed and obs["completeness"].value < 0.99
    assert not obs["uniqueness"].passed and obs["uniqueness"].value > 0
    assert not obs["freshness"].passed and obs["freshness"].value > 24 and obs["freshness"].severity == "high"


def test_evidence_never_contains_row_data(cp, clock, contract):
    text = json.dumps([o.evidence for o in _bad(cp, clock, contract)], default=str)
    assert "PAY-" not in text and "C00" not in text      # nada de linhas/IDs de clientes na evidência


# ------------------------------------------------------------------ SLI/SLO
def test_sli_is_na_without_denominator(cp):
    sli = cp.monitor.sli(DS)
    assert sli["value"] is None and sli["status"] == "N/A" and sli["denominator"] == 0


def test_sli_numerator_denominator_window_and_target(cp, clock, contract):
    cp.monitor.record(_good(cp, clock, contract))
    clock.advance(hours=1)
    cp.monitor.record(_bad(cp, clock, contract))
    sli = cp.monitor.sli(DS)
    assert (sli["numerator"], sli["denominator"]) == (4, 8) and sli["value"] == 0.5
    assert sli["status"] == "VIOLATED" and sli["target"] == 0.99 and sli["window_days"] == 30
    clock.advance(days=31)                                   # tudo sai da janela
    assert cp.monitor.sli(DS)["status"] == "N/A"


# ------------------------------------------------------------------ incidentes
def _open_failures(cp, clock, contract):
    cp.monitor.record(_bad(cp, clock, contract))
    return cp.incidents.open_from_observations(_bad(cp, clock, contract))


def test_incident_created_with_owner_evidence_and_downstream(cp, clock, contract):
    cp.lineage_events = []                                     # sem eventos: só o declarado
    incidents = _open_failures(cp, clock, contract)
    assert {i["rule"] for i in incidents} == {"contract", "completeness", "uniqueness", "freshness"}
    inc = next(i for i in incidents if i["rule"] == "contract")
    assert inc["status"] == "DETECTED" and inc["severity"] == "critical"
    assert inc["owner"] == "finance-data@argus" and inc["steward"] == "carla.steward"
    assert inc["evidence"][0]["breaking"] and inc["detected_at"]
    assert "impact" in inc and inc["duration_minutes"] == 0.0


def test_open_incident_is_not_duplicated_evidence_appended(cp, clock, contract):
    first = _open_failures(cp, clock, contract)
    clock.advance(hours=1)
    again = cp.incidents.open_from_observations(_bad(cp, clock, contract))
    assert len(cp.incidents.list()) == len(first)
    assert len(again[0]["evidence"]) == 2


def test_full_lifecycle_with_required_fields_and_history(cp, clock, contract, who):
    inc = next(i for i in _open_failures(cp, clock, contract) if i["rule"] == "contract")
    iid = inc["incident_id"]
    carla, bruno = who("carla.steward"), who("bruno.eng")
    cp.incidents.transition(carla, iid, "TRIAGED", "triado")
    with pytest.raises(IncidentError) as e:
        cp.incidents.transition(carla, iid, "ASSIGNED", "sem responsável")
    assert e.value.code == "ASSIGNEE_REQUIRED"
    cp.incidents.transition(carla, iid, "ASSIGNED", "atribuído", assignee="bruno.eng")
    cp.incidents.transition(bruno, iid, "MITIGATING", "em correção")
    with pytest.raises(IncidentError) as e:
        cp.incidents.transition(bruno, iid, "RESOLVED", "feito")
    assert e.value.code == "CORRECTIVE_ACTION_REQUIRED"
    clock.advance(minutes=45)
    done = cp.incidents.transition(bruno, iid, "RESOLVED", "feito", corrective_action="reprocessar partição")
    assert done["corrective_action"] == "reprocessar partição" and done["duration_minutes"] == 45.0
    closed = cp.incidents.transition(carla, iid, "CLOSED", "validado")
    assert closed["status"] == "CLOSED" and closed["closed_at"]
    assert [h["to_status"] for h in cp.incidents.history(iid)] == [
        "DETECTED", "TRIAGED", "ASSIGNED", "MITIGATING", "RESOLVED", "CLOSED"]


def test_invalid_transitions_and_empty_notes_rejected(cp, clock, contract, who):
    iid = _open_failures(cp, clock, contract)[0]["incident_id"]
    with pytest.raises(IncidentError) as e:
        cp.incidents.transition(who("carla.steward"), iid, "RESOLVED", "pulando etapas", corrective_action="x")
    assert e.value.code == "INVALID_TRANSITION"
    with pytest.raises(IncidentError) as e:
        cp.incidents.transition(who("carla.steward"), iid, "TRIAGED", "   ")
    assert e.value.code == "NOTE_REQUIRED"


def test_only_authorized_humans_can_transition(cp, clock, contract, who):
    iid = _open_failures(cp, clock, contract)[0]["incident_id"]
    for ctx in (who("ana.analista"), who("elisa.auditoria"), cp.auth.issue_agent("agente.copiloto", "carla.steward")):
        with pytest.raises(IncidentError) as e:
            cp.incidents.transition(ctx, iid, "TRIAGED", "tentativa")
        assert e.value.code == "NOT_ALLOWED"
    assert cp.incidents.get(iid)["status"] == "DETECTED"


def test_reopen_requires_documented_reason(cp, clock, contract, who):
    iid = next(i for i in _open_failures(cp, clock, contract) if i["rule"] == "contract")["incident_id"]
    carla, bruno = who("carla.steward"), who("bruno.eng")
    with pytest.raises(IncidentError) as e:
        cp.incidents.reopen(carla, iid, "motivo longo o bastante")
    assert e.value.code == "NOT_REOPENABLE"
    cp.incidents.transition(carla, iid, "TRIAGED", "t")
    cp.incidents.transition(carla, iid, "ASSIGNED", "a", assignee="bruno.eng")
    cp.incidents.transition(bruno, iid, "MITIGATING", "m")
    cp.incidents.transition(bruno, iid, "RESOLVED", "r", corrective_action="fix")
    with pytest.raises(IncidentError) as e:
        cp.incidents.reopen(carla, iid, "curto")
    assert e.value.code == "REASON_REQUIRED"
    back = cp.incidents.reopen(carla, iid, "falha voltou após novo deploy do pipeline")
    assert back["status"] == "TRIAGED" and back["reopen_count"] == 1 and back["resolved_at"] is None


def test_escalation_after_policy_window(cp, clock, contract):
    _open_failures(cp, clock, contract)
    clock.advance(minutes=29)
    assert cp.incidents.escalate_due() == []
    clock.advance(minutes=2)                                 # crítico: 30 min
    escalated = cp.incidents.escalate_due()
    assert len(escalated) == 1 and cp.incidents.get(escalated[0])["severity"] == "critical"
    assert cp.audit.events(action="incident.escalated")
    clock.advance(hours=2)                                   # high: 120 min
    assert len(cp.incidents.escalate_due()) == 3


def test_incident_metrics(cp, clock, contract, who):
    assert cp.incidents.metrics()["mttr_minutes"] is None
    iid = next(i for i in _open_failures(cp, clock, contract) if i["rule"] == "contract")["incident_id"]
    carla, bruno = who("carla.steward"), who("bruno.eng")
    cp.incidents.transition(carla, iid, "TRIAGED", "t")
    cp.incidents.transition(carla, iid, "ASSIGNED", "a", assignee="bruno.eng")
    cp.incidents.transition(bruno, iid, "MITIGATING", "m")
    clock.advance(minutes=60)
    cp.incidents.transition(bruno, iid, "RESOLVED", "r", corrective_action="fix")
    m = cp.incidents.metrics()
    assert m["mttr_minutes"] == 60.0 and m["resolved"] == 1 and m["open"] == 4


# ------------------------------------------------------------------ integração com o relatório do pipeline
def test_dq_report_from_pipeline_is_ingested(tmp_path, cp):
    report = {"generated_at": "2026-11-04T08:00:00+00:00", "tables": [{
        "table_name": "crm_customer", "rules": [
            {"type": "not_null", "column": "crm_customer_id", "severity": "hard", "description": "pk",
             "total_rows": 100, "failed_count": 0, "pass_rate": 1.0},
            {"type": "format", "column": "email", "severity": "soft", "description": "email",
             "total_rows": 100, "failed_count": 7, "pass_rate": 0.93}]}]}
    path = tmp_path / "dq.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    obs = observations_from_dq_report(path, QualityPolicy.load())
    assert [o.passed for o in obs] == [True, False] and obs[1].severity == "medium"
    cp.monitor.record(obs)
    incidents = cp.incidents.open_from_observations(obs)
    assert len(incidents) == 1 and incidents[0]["dataset"] == "silver.crm_customer"


def test_real_dq_report_in_repo_is_consumable():
    path = Path(__file__).resolve().parents[2] / "data_quality" / "reports" / "dq_report.json"
    if not path.exists():
        pytest.skip("dq_report.json não gerado neste ambiente (make seed + pipeline)")
    obs = observations_from_dq_report(path, QualityPolicy.load())
    assert obs and all(o.dataset.startswith("silver.") for o in obs)
