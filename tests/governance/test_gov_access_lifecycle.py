"""Ciclo de vida de acessos: solicitação, aprovação, expiração, revogação, revisão, excesso."""
import pytest

from governance.control_plane.access.lifecycle import AccessError

SRC = "silver.payment_finance"      # confidential; steward carla.steward; owner finance-data@argus


def _request(cp, who, days=7, action="data.read", note="Conciliação mensal de pagamentos para o fechamento."):
    return cp.access.request_access(who("ana.analista"), SRC, action, note, days)


def test_request_needs_business_justification_and_valid_duration(cp, who):
    with pytest.raises(AccessError) as e:
        _request(cp, who, note="preciso")
    assert e.value.code == "JUSTIFICATION_REQUIRED"
    with pytest.raises(AccessError) as e:
        _request(cp, who, days=31)                       # confidential: máximo 30 dias
    assert e.value.code == "DURATION_EXCEEDS_POLICY"


def test_non_grantable_action_rejected(cp, who):
    with pytest.raises(AccessError) as e:
        cp.access.request_access(who("ana.analista"), SRC, "access.approve", "x" * 30, 5)
    assert e.value.code == "ACTION_NOT_GRANTABLE"


def test_redundant_request_is_rejected(cp, who):
    with pytest.raises(AccessError) as e:
        cp.access.request_access(who("diego.owner"), SRC, "data.read", "Preciso ler os dados do meu domínio.", 5)
    assert e.value.code == "ALREADY_PERMITTED"


def test_agents_cannot_request_access(cp):
    agent = cp.auth.issue_agent("agente.copiloto", "ana.analista")
    with pytest.raises(AccessError):
        cp.access.request_access(agent, SRC, "data.read", "x" * 30, 5)


def test_approved_request_creates_expiring_grant_and_allows_access(cp, who, resource, clock):
    req = _request(cp, who)
    assert not cp.rbac.authorize(who("ana.analista"), "data.read", resource(SRC)).allowed
    out = cp.access.decide(who("carla.steward"), req["request_id"], True, "ok")
    assert out["status"] == "APPROVED" and out["grant_id"]
    d = cp.rbac.authorize(who("ana.analista"), "data.read", resource(SRC))
    assert d.allowed and d.via == f"grant:{out['grant_id']}"
    # a concessão vale só para o ativo/ação aprovados
    assert not cp.rbac.authorize(who("ana.analista"), "data.read", resource("silver.crm_customer")).allowed
    assert not cp.rbac.authorize(who("ana.analista"), "data.write", resource(SRC)).allowed


def test_denied_request_grants_nothing(cp, who, resource):
    req = _request(cp, who)
    out = cp.access.decide(who("carla.steward"), req["request_id"], False, "sem necessidade")
    assert out["status"] == "DENIED" and out["grant_id"] is None
    assert not cp.rbac.authorize(who("ana.analista"), "data.read", resource(SRC)).allowed
    assert cp.db.conn.execute("SELECT COUNT(*) FROM access_grants").fetchone()[0] == 0


def test_expired_grant_stops_working_and_is_marked(cp, who, resource, clock):
    req = _request(cp, who, days=3)
    gid = cp.access.decide(who("carla.steward"), req["request_id"], True, "ok")["grant_id"]
    clock.advance(days=3, seconds=1)
    assert not cp.rbac.authorize(who("ana.analista"), "data.read", resource(SRC)).allowed  # vale já na checagem
    assert cp.access.expire_due() == [gid]
    row = cp.db.conn.execute("SELECT status FROM access_grants WHERE grant_id=?", (gid,)).fetchone()
    assert row["status"] == "EXPIRED"
    assert cp.audit.events(action="access.expired")


def test_wrong_approver_and_self_approval_blocked_and_audited(cp, who):
    req = _request(cp, who)
    with pytest.raises(AccessError) as e:
        cp.access.decide(who("bruno.eng"), req["request_id"], True, "tentativa")
    assert e.value.code == "NOT_ALLOWED"
    with pytest.raises(AccessError):
        cp.access.decide(who("rui.sales"), req["request_id"], True, "outro domínio")   # sem escopo
    assert len(cp.audit.events(action="access.decision_blocked")) >= 1
    # segregação de funções: dono que também solicitou não aprova a própria solicitação
    own = cp.access.request_access(who("carla.steward"), SRC, "data.read_unmasked",
                                   "Investigação de divergência exige dado sem máscara.", 5)
    with pytest.raises(AccessError) as e2:
        cp.access.decide(who("carla.steward"), own["request_id"], True, "me aprovo")   # steward do ativo
    assert e2.value.code == "SEGREGATION_OF_DUTIES"
    # outro responsável do escopo aprova normalmente
    assert cp.access.decide(who("diego.owner"), own["request_id"], True, "justificativa conferida")["status"] == "APPROVED"


def test_agent_cannot_approve_even_for_owner(cp, who):
    req = _request(cp, who)
    agent = cp.auth.issue_agent("agente.copiloto", "diego.owner")
    with pytest.raises(AccessError):
        cp.access.decide(agent, req["request_id"], True, "aprovação automática")
    assert cp.db.conn.execute("SELECT COUNT(*) FROM access_grants").fetchone()[0] == 0


def test_cannot_decide_twice(cp, who):
    req = _request(cp, who)
    cp.access.decide(who("carla.steward"), req["request_id"], False, "não")
    with pytest.raises(AccessError) as e:
        cp.access.decide(who("carla.steward"), req["request_id"], True, "agora sim")
    assert e.value.code == "NOT_PENDING"


def test_revocation_by_authorized_party(cp, who, resource):
    gid = cp.access.decide(who("carla.steward"), _request(cp, who)["request_id"], True, "ok")["grant_id"]
    with pytest.raises(AccessError):
        cp.access.revoke(who("ana.analista"), gid, "eu mesma")
    cp.access.revoke(who("diego.owner"), gid, "projeto encerrado")
    assert not cp.rbac.authorize(who("ana.analista"), "data.read", resource(SRC)).allowed


def test_periodic_review_flags_and_keeps_or_revokes(cp, who, clock):
    gid = cp.access.decide(who("carla.steward"), _request(cp, who, days=30)["request_id"], True, "ok")["grant_id"]
    assert cp.access.reviews_due() == []
    clock.advance(days=91)
    cp.db.conn.execute("UPDATE access_grants SET expires_at='2099-01-01T00:00:00Z'")   # força vigência
    assert [g["grant_id"] for g in cp.access.reviews_due()] == [gid]
    cp.access.review(who("carla.steward"), gid, keep=True, note="ainda necessário")
    assert cp.access.reviews_due() == []


def test_excess_privilege_findings(cp, who, clock):
    gid = cp.access.decide(who("carla.steward"), _request(cp, who, days=7)["request_id"], True, "ok")["grant_id"]
    clock.advance(days=40)
    cp.db.conn.execute("UPDATE access_grants SET expires_at='2099-01-01T00:00:00Z' WHERE grant_id=?", (gid,))
    types = {f["type"] for f in cp.access.excess_privileges(cp.auth._identities)}
    assert {"grant_exceeds_policy", "grant_unused"} <= types
    # concessão redundante: o papel do titular já cobre a ação
    cp.db.conn.execute(
        "INSERT INTO access_grants (grant_id, request_id, principal_id, asset_id, action, granted_by, granted_at,"
        " expires_at, status, last_used_at) VALUES ('GRT-X','R','ana.analista','customer-360','data.read','carla',"
        "?,'2099-01-01T00:00:00Z','ACTIVE',?)", (clock.now_iso(), clock.now_iso()))
    types = {f["type"] for f in cp.access.excess_privileges(cp.auth._identities)}
    assert "grant_redundant_with_role" in types


def test_access_events_are_audited_with_correlation(cp, who):
    req = _request(cp, who)
    cp.access.decide(who("carla.steward"), req["request_id"], True, "ok")
    actions = [e.action for e in cp.audit.events()]
    assert "access.requested" in actions and "access.approved" in actions
    approved = cp.audit.events(action="access.approved")[0]
    assert approved.detail["approval_evidence"]["note"] == "ok" and approved.correlation_id
    assert cp.audit.verify()["ok"]
