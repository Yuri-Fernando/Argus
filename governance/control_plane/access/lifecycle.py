"""Ciclo de vida de acessos: solicitação -> aprovação -> concessão com prazo -> expiração/revogação
-> revisão periódica -> identificação de privilégios excessivos. Tudo auditado com correlation ID.

Regras (todas testadas):
- solicitação exige justificativa mínima e prazo dentro do limite da classificação do ativo;
- só aprova quem tem ``access.approve`` no escopo do ativo; ninguém aprova a própria solicitação
  (segregação de funções); agentes nunca aprovam, revogam ou concedem;
- solicitação negada não cria concessão; concessão expirada deixa de valer na hora (a checagem usa
  ``expires_at``) e ``expire_due`` a marca como EXPIRED;
- uma concessão só vale para o principal, ativo e ação aprovados.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Callable

from ..audit import AuditLog
from ..clock import Clock, iso, parse_ts
from ..domain import Asset
from ..security import AuthContext, AuthError, Authenticator
from ..store import ControlPlaneDB
from .rbac import RBACEngine, ResourceRef


class AccessError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class AccessService:
    def __init__(self, db: ControlPlaneDB, audit: AuditLog, rbac: RBACEngine, auth: Authenticator,
                 asset_lookup: Callable[[str], Asset | None], clock: Clock | None = None,
                 id_factory: Callable[[str], str] | None = None) -> None:
        self.db, self.audit, self.rbac, self.auth = db, audit, rbac, auth
        self.policy = rbac.policy
        self.asset_lookup = asset_lookup
        self.clock = clock or Clock()
        self._counters: dict[str, int] = {}
        self._id = id_factory or self._default_id

    def _default_id(self, prefix: str) -> str:
        self._counters[prefix] = self._counters.get(prefix, 0) + 1
        return f"{prefix}-{self._counters[prefix]:04d}"

    def _resource(self, asset_id: str) -> ResourceRef:
        asset = self.asset_lookup(asset_id)
        if asset is None:
            raise AccessError("UNKNOWN_ASSET", f"ativo não catalogado: {asset_id}")
        return ResourceRef.from_asset(asset)

    def _principal(self, ctx: AuthContext):
        try:
            return self.auth.verify(ctx)
        except AuthError as exc:
            self.audit.record(actor=ctx.principal_id, action="access.invalid_context",
                              resource="-", outcome="DENY", reason=str(exc))
            raise AccessError("INVALID_CONTEXT", str(exc)) from exc

    # ---- solicitação ----------------------------------------------------------------------------
    def request_access(self, ctx: AuthContext, asset_id: str, action: str, justification: str,
                       days: int) -> dict[str, Any]:
        corr = self.audit.new_correlation_id()
        principal = self._principal(ctx)
        resource = self._resource(asset_id)
        decision = self.rbac.authorize(ctx, "access.request", resource, correlation_id=corr)
        if not decision.allowed:
            raise AccessError("NOT_ALLOWED", decision.reason)
        if principal.kind == "agent":
            raise AccessError("AGENT_FORBIDDEN", "agentes não solicitam acesso para si")
        if action not in self.policy.grantable_actions:
            raise AccessError("ACTION_NOT_GRANTABLE", f"{action} não é concedível por solicitação")
        if len((justification or "").strip()) < self.policy.min_justification_chars:
            raise AccessError("JUSTIFICATION_REQUIRED", "justificativa de negócio insuficiente")
        max_days = self.policy.max_days_for(resource)
        if not 1 <= days <= max_days:
            raise AccessError("DURATION_EXCEEDS_POLICY", f"prazo máximo para este ativo: {max_days} dias")
        if self.rbac._role_match(principal, action, resource):
            raise AccessError("ALREADY_PERMITTED", "o papel atual já cobre a ação; não é necessária concessão")
        request_id = self._id("REQ")
        self.db.conn.execute(
            "INSERT INTO access_requests (request_id, requester, asset_id, action, justification, "
            "requested_days, status, created_at) VALUES (?,?,?,?,?,?,'PENDING',?)",
            (request_id, principal.principal_id, asset_id, action, justification.strip(), days,
             self.clock.now_iso()))
        self.db.conn.commit()
        self.audit.record(actor=principal.principal_id, action="access.requested", resource=asset_id,
                          outcome="PENDING", correlation_id=corr, request_id=request_id,
                          requested_action=action, days=days, justification=justification.strip())
        return {"request_id": request_id, "status": "PENDING", "correlation_id": corr}

    # ---- decisão --------------------------------------------------------------------------------
    def decide(self, ctx: AuthContext, request_id: str, approve: bool, note: str = "") -> dict[str, Any]:
        corr = self.audit.new_correlation_id()
        principal = self._principal(ctx)
        req = self._request(request_id)
        if req["status"] != "PENDING":
            raise AccessError("NOT_PENDING", f"solicitação já está {req['status']}")
        resource = self._resource(req["asset_id"])
        decision = self.rbac.authorize(ctx, "access.approve", resource, correlation_id=corr)
        if not decision.allowed:
            self.audit.record(actor=principal.principal_id, action="access.decision_blocked",
                              resource=req["asset_id"], outcome="DENY", correlation_id=corr,
                              request_id=request_id, reason=decision.reason)
            raise AccessError("NOT_ALLOWED", decision.reason)
        if principal.principal_id == req["requester"]:
            self.audit.record(actor=principal.principal_id, action="access.decision_blocked",
                              resource=req["asset_id"], outcome="DENY", correlation_id=corr,
                              request_id=request_id, reason="segregação de funções: auto-aprovação")
            raise AccessError("SEGREGATION_OF_DUTIES", "ninguém aprova a própria solicitação")
        now = self.clock.now()
        status = "APPROVED" if approve else "DENIED"
        self.db.conn.execute(
            "UPDATE access_requests SET status=?, decided_by=?, decided_at=?, decision_note=? "
            "WHERE request_id=?", (status, principal.principal_id, iso(now), note, request_id))
        grant_id = None
        if approve:
            grant_id = self._id("GRT")
            self.db.conn.execute(
                "INSERT INTO access_grants (grant_id, request_id, principal_id, asset_id, action, "
                "granted_by, granted_at, expires_at, status) VALUES (?,?,?,?,?,?,?,?, 'ACTIVE')",
                (grant_id, request_id, req["requester"], req["asset_id"], req["action"],
                 principal.principal_id, iso(now), iso(now + timedelta(days=req["requested_days"]))))
        self.db.conn.commit()
        self.audit.record(actor=principal.principal_id, action="access.approved" if approve else "access.denied",
                          resource=req["asset_id"], outcome=status, correlation_id=corr,
                          request_id=request_id, requester=req["requester"], grant_id=grant_id,
                          approval_evidence={"approver_via": decision.via, "note": note})
        return {"request_id": request_id, "status": status, "grant_id": grant_id, "correlation_id": corr}

    def _request(self, request_id: str) -> dict[str, Any]:
        row = self.db.conn.execute("SELECT * FROM access_requests WHERE request_id=?",
                                   (request_id,)).fetchone()
        if row is None:
            raise AccessError("UNKNOWN_REQUEST", request_id)
        return dict(row)

    # ---- revogação, expiração, revisão -----------------------------------------------------------
    def revoke(self, ctx: AuthContext, grant_id: str, reason: str) -> dict[str, Any]:
        corr = self.audit.new_correlation_id()
        principal = self._principal(ctx)
        grant = self._grant(grant_id)
        resource = self._resource(grant["asset_id"])
        decision = self.rbac.authorize(ctx, "access.revoke", resource, correlation_id=corr)
        if not decision.allowed:
            raise AccessError("NOT_ALLOWED", decision.reason)
        if grant["status"] != "ACTIVE":
            raise AccessError("NOT_ACTIVE", f"concessão está {grant['status']}")
        self.db.conn.execute(
            "UPDATE access_grants SET status='REVOKED', revoked_at=?, revoked_by=?, revoke_reason=? "
            "WHERE grant_id=?", (self.clock.now_iso(), principal.principal_id, reason, grant_id))
        self.db.conn.commit()
        self.audit.record(actor=principal.principal_id, action="access.revoked", resource=grant["asset_id"],
                          outcome="REVOKED", correlation_id=corr, grant_id=grant_id, reason=reason)
        return {"grant_id": grant_id, "status": "REVOKED"}

    def expire_due(self) -> list[str]:
        """Marca como EXPIRED toda concessão vencida (rotina de sistema, auditada)."""
        now = self.clock.now_iso()
        rows = self.db.conn.execute(
            "SELECT grant_id, asset_id, principal_id FROM access_grants WHERE status='ACTIVE' "
            "AND expires_at <= ?", (now,)).fetchall()
        for r in rows:
            self.db.conn.execute("UPDATE access_grants SET status='EXPIRED', revoked_at=?, "
                                 "revoke_reason='expirada' WHERE grant_id=?", (now, r["grant_id"]))
            self.audit.record(actor="system:expiry", action="access.expired", resource=r["asset_id"],
                              outcome="EXPIRED", grant_id=r["grant_id"], principal=r["principal_id"])
        self.db.conn.commit()
        return [r["grant_id"] for r in rows]

    def reviews_due(self) -> list[dict[str, Any]]:
        limit = iso(self.clock.now() - timedelta(days=self.policy.review_period_days))
        rows = self.db.conn.execute(
            "SELECT * FROM access_grants WHERE status='ACTIVE' AND COALESCE(last_reviewed_at, granted_at) <= ?",
            (limit,)).fetchall()
        return [dict(r) for r in rows]

    def review(self, ctx: AuthContext, grant_id: str, keep: bool, note: str = "") -> dict[str, Any]:
        principal = self._principal(ctx)
        grant = self._grant(grant_id)
        if not keep:
            return self.revoke(ctx, grant_id, f"revisão periódica: {note}")
        decision = self.rbac.authorize(ctx, "access.approve", self._resource(grant["asset_id"]))
        if not decision.allowed:
            raise AccessError("NOT_ALLOWED", decision.reason)
        self.db.conn.execute("UPDATE access_grants SET last_reviewed_at=? WHERE grant_id=?",
                             (self.clock.now_iso(), grant_id))
        self.db.conn.commit()
        self.audit.record(actor=principal.principal_id, action="access.reviewed",
                          resource=grant["asset_id"], outcome="KEPT", grant_id=grant_id, note=note)
        return {"grant_id": grant_id, "status": "ACTIVE", "reviewed": True}

    def _grant(self, grant_id: str) -> dict[str, Any]:
        row = self.db.conn.execute("SELECT * FROM access_grants WHERE grant_id=?", (grant_id,)).fetchone()
        if row is None:
            raise AccessError("UNKNOWN_GRANT", grant_id)
        return dict(row)

    # ---- privilégios excessivos ---------------------------------------------------------------------
    def excess_privileges(self, identities: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        """Achados: (a) concessão acima do prazo da política, (b) concessão redundante com o papel,
        (c) concessão sem uso no período, (d) acúmulo de papéis em conflito (segregação de funções)."""
        findings: list[dict[str, Any]] = []
        now = self.clock.now()
        unused_cutoff = now - timedelta(days=self.policy.unused_grant_days)
        for g in self.rbac.active_grants():
            asset = self.asset_lookup(g["asset_id"])
            resource = ResourceRef.from_asset(asset) if asset else None
            duration = self.rbac.days_between(g["granted_at"], g["expires_at"])
            if resource and duration > self.policy.max_days_for(resource):
                findings.append({"type": "grant_exceeds_policy", "grant_id": g["grant_id"],
                                 "principal": g["principal_id"], "days": round(duration, 1)})
            ident = identities.get(g["principal_id"])
            if resource and ident:
                holder = self.auth.principal_of(g["principal_id"])
                if self.rbac._role_match(holder, g["action"], resource):
                    findings.append({"type": "grant_redundant_with_role", "grant_id": g["grant_id"],
                                     "principal": g["principal_id"]})
            last_seen = parse_ts(g["last_used_at"] or g["granted_at"])
            if last_seen <= unused_cutoff:
                findings.append({"type": "grant_unused", "grant_id": g["grant_id"],
                                 "principal": g["principal_id"], "since": iso(last_seen)})
        for v in self.rbac.sod_violations(identities):
            findings.append({"type": "segregation_of_duties", **v})
        return findings
