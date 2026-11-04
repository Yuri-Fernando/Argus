"""Auditoria (hash encadeado, redação) e autenticação/RBAC server-side."""
import json

import pytest

from governance.control_plane.audit import REDACTED, redact
from governance.control_plane.domain import Asset, AssetType, Classification
from governance.control_plane.security import AuthError


# ------------------------------------------------------------------ auditoria
def test_audit_chain_verifies_and_detects_tampering(cp):
    for i in range(5):
        cp.audit.record(actor="a", action="x", resource=f"r{i}", outcome="OK", n=i)
    assert cp.audit.verify()["ok"]
    cp.db.conn.execute("UPDATE audit_events SET outcome='DENY' WHERE seq=3")
    broken = cp.audit.verify()
    assert not broken["ok"] and broken["first_broken_seq"] == 3


def test_audit_detects_deleted_middle_event(cp):
    for i in range(4):
        cp.audit.record(actor="a", action="x", resource="r", outcome="OK", n=i)
    cp.db.conn.execute("DELETE FROM audit_events WHERE seq=2")
    assert not cp.audit.verify()["ok"]


def test_audit_truncation_detectable_only_with_external_head(cp):
    for i in range(3):
        cp.audit.record(actor="a", action="x", resource="r", outcome="OK", n=i)
    external_head = cp.audit.head()
    cp.db.conn.execute("DELETE FROM audit_events WHERE seq=3")
    assert cp.audit.verify()["ok"]                      # a cadeia remanescente é consistente...
    assert cp.audit.head() != external_head             # ...mas a ponta ancorada fora denuncia o corte


def test_redaction_removes_secrets_and_personal_data():
    dirty = {"token": "abc", "note": "CPF 123.456.789-09 e e-mail ana@corp.com",
             "nested": {"password": "x", "auth": "Bearer eyJhbGciOi.payload.sig"},
             "pat": "sbp_0123456789abcdef", "ok": 5}
    clean = redact(dirty)
    assert clean["token"] == REDACTED and clean["nested"]["password"] == REDACTED
    assert "123.456.789-09" not in json.dumps(clean) and "ana@corp.com" not in json.dumps(clean)
    assert "eyJhbGciOi" not in json.dumps(clean) and "sbp_0123" not in json.dumps(clean)
    assert clean["ok"] == 5


def test_no_sensitive_data_reaches_audit_log(cp, who):
    cp.audit.record(actor="x", action="probe", resource="r", outcome="OK",
                    cpf="123.456.789-09", api_key="sk-abcdefghijk123",
                    note="contato ana@corp.com token Bearer abc.def.ghi")
    raw = json.dumps([(e.detail, e.resource) for e in cp.audit.events()])
    for leak in ("123.456.789-09", "sk-abcdefghijk123", "ana@corp.com", "abc.def.ghi"):
        assert leak not in raw


def test_every_decision_has_correlation_id(cp, who, resource):
    cp.rbac.authorize(who("ana.analista"), "data.read", resource("silver.payment_finance"))
    ev = cp.audit.events(action="authz.decision")[0]
    assert ev.correlation_id.startswith("corr-") and ev.outcome == "DENY"


# ------------------------------------------------------------------ autenticação
def test_forged_roles_are_rejected_and_audited(cp, who, resource):
    forged = who("ana.analista").with_roles(("data_owner",))
    d = cp.rbac.authorize(forged, "access.approve", resource("silver.payment_finance"))
    assert not d.allowed and d.via == "invalid_context"
    assert cp.audit.events(outcome="DENY")[-1].detail["via"] == "invalid_context"


def test_signature_from_other_key_is_rejected(cp):
    from governance.control_plane.security import Authenticator
    other = Authenticator.from_yaml(signing_key=b"different-key-00000000000000000")
    with pytest.raises(AuthError):
        cp.auth.verify(other.issue("diego.owner"))


def test_agents_cannot_use_issue_and_need_human(cp):
    with pytest.raises(AuthError):
        cp.auth.issue("agente.monitor")
    with pytest.raises(AuthError):
        cp.auth.issue_agent("agente.monitor", "agente.copiloto")      # humano obrigatório
    with pytest.raises(AuthError):
        cp.auth.issue("desconhecido")


# ------------------------------------------------------------------ RBAC
def test_analyst_cannot_read_restricted_dataset(cp, who, resource):
    d = cp.rbac.authorize(who("ana.analista"), "data.read", resource("silver.payment_finance"))
    assert not d.allowed and d.via == "deny_by_default"


def test_analyst_reads_gold_product_within_classification(cp, who, resource):
    assert cp.rbac.authorize(who("ana.analista"), "data.read", resource("customer-360")).allowed
    assert not cp.rbac.authorize(who("ana.analista"), "data.read", resource("revenue")).allowed  # confidential


def test_steward_reads_metadata_but_no_unmasked_by_role(cp, who, resource):
    r = resource("silver.payment_finance")
    assert cp.rbac.authorize(who("carla.steward"), "metadata.read", r).allowed
    assert not cp.rbac.authorize(who("carla.steward"), "data.read_unmasked", r).allowed


def test_unclassified_asset_is_treated_as_most_sensitive(cp, who, resource):
    r = resource("silver.web_event")                 # sem classificação na fixture
    assert r.classification is None
    assert not cp.rbac.authorize(who("ana.analista"), "data.read", r).allowed
    assert not cp.rbac.authorize(who("bruno.eng"), "data.read", r).allowed  # engenheiro: até confidential


def test_owner_scope_blocks_owner_of_other_domain(cp, who, resource):
    r = resource("silver.payment_finance")           # owner finance-data@argus
    assert cp.rbac.authorize(who("diego.owner"), "access.approve", r).allowed
    assert not cp.rbac.authorize(who("rui.sales"), "access.approve", r).allowed


def test_auditor_reads_audit_but_cannot_approve_or_read_data(cp, who, resource):
    r = resource("silver.payment_finance")
    a = who("elisa.auditoria")
    assert cp.rbac.authorize(a, "audit.read", r).allowed
    assert not cp.rbac.authorize(a, "access.approve", r).allowed
    assert not cp.rbac.authorize(a, "data.read", r).allowed


def test_agent_never_exceeds_the_human_it_represents(cp, who, resource):
    r = resource("silver.payment_finance")
    agent_for_analyst = cp.auth.issue_agent("agente.copiloto", "ana.analista")
    agent_for_owner = cp.auth.issue_agent("agente.copiloto", "diego.owner")
    # metadados não sensíveis: interseção permite; dado confidencial: agente não tem papel próprio
    internal = resource("customer-360")
    assert cp.rbac.authorize(agent_for_owner, "metadata.read", internal).allowed
    d = cp.rbac.authorize(agent_for_owner, "data.read", r)
    assert not d.allowed and d.via == "agent_role_limit"
    # papel do agente só cobre metadados até "internal": confidencial é negado mesmo para o dono
    assert cp.rbac.authorize(agent_for_owner, "metadata.read", r).via == "agent_role_limit"
    # humano sem permissão => agente sem permissão (interseção): analista não lê Silver restrita via agente
    assert not cp.rbac.authorize(agent_for_analyst, "data.read", r).allowed
    assert cp.rbac.authorize(agent_for_analyst, "metadata.read", internal).allowed


@pytest.mark.parametrize("action", ["access.approve", "access.revoke", "policy.change", "ai.approve",
                                    "catalog.update", "data.read_unmasked", "data.write"])
def test_agents_are_denied_privileged_actions_even_for_owner(cp, who, resource, action):
    agent = cp.auth.issue_agent("agente.copiloto", "diego.owner")
    d = cp.rbac.authorize(agent, action, resource("silver.payment_finance"))
    assert not d.allowed and d.via == "agent_denied_action"


def test_agent_cannot_borrow_identity_of_another_human_via_tampering(cp, resource):
    agent = cp.auth.issue_agent("agente.copiloto", "ana.analista")
    from dataclasses import replace
    tampered = replace(agent, on_behalf_of="diego.owner")      # sem reassinar
    assert cp.rbac.authorize(tampered, "metadata.read", resource("customer-360")).via == "invalid_context"


def test_sod_conflicts_detected_in_identity_registry(cp):
    idents = {"x": {"id": "x", "kind": "human", "roles": ["data_engineer", "security_auditor"]},
              "y": {"id": "y", "kind": "human", "roles": ["data_analyst"]}}
    found = cp.rbac.sod_violations(idents)
    assert found == [{"principal": "x", "conflict": ["data_engineer", "security_auditor"]}]
    assert cp.rbac.sod_violations({i["id"]: i for i in cp.auth._identities.values()}) == []


def test_asset_dataclass_roundtrip_keeps_governance_state():
    a = Asset("p", "p", asset_type=AssetType.DATA_PRODUCT, data_owner="t", classification=Classification.INTERNAL)
    assert Asset.from_dict(a.to_dict()) == a and a.state.value == "PENDING"
