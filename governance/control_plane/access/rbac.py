"""Motor de autorização: deny by default, menor privilégio, recurso + ação + contexto.

Decisão = (1) papel do principal cobre ação/camada/classificação/escopo do dono, ou (2) existe
concessão temporária ativa e não expirada para (principal, ativo, ação). Caso contrário, nega.
Agentes: interseção entre o papel do agente e as permissões do humano representado; ações da
lista ``agent_denied_actions`` nunca são permitidas a agentes.

Isto é **simulação local determinística de autorização**. O enforcement efetivo no cloud
(Unity Catalog / Snowflake) depende dos grants aplicados lá; ver ``terraform_diff.py``.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ..audit import AuditLog
from ..clock import Clock, iso, parse_ts
from ..domain import Asset, AssetType, Classification, Decision, Principal
from ..security import AuthContext, AuthError, Authenticator
from ..store import ControlPlaneDB

POLICIES = Path(__file__).resolve().parents[1] / "policies"
KNOWN_LAYERS = ("bronze", "silver", "gold", "ml", "monitoring", "quarantine")
IMPLIES = {"data.read": ("data.read", "data.read_unmasked")}   # ação pedida -> ações que bastam


@dataclass(frozen=True)
class ResourceRef:
    asset_id: str
    layer: str
    classification: Classification | None
    data_owner: str | None
    data_steward: str | None

    @classmethod
    def from_asset(cls, asset: Asset) -> "ResourceRef":
        return cls(asset.asset_id, layer_of(asset), asset.classification, asset.data_owner,
                   asset.data_steward)

    @property
    def effective_level(self) -> int:
        """Sem classificação => tratado como o nível mais alto (fail-safe)."""
        return (self.classification or Classification.RESTRICTED).level


def layer_of(asset: Asset) -> str:
    if asset.asset_type is AssetType.DATA_PRODUCT:
        return "product"
    prefix = asset.asset_id.split(".", 1)[0]
    return prefix if prefix in KNOWN_LAYERS else "unknown"


class RBACPolicy:
    def __init__(self, raw: dict[str, Any]) -> None:
        self.raw = raw
        self.roles: dict[str, list[dict[str, Any]]] = raw["roles"]
        self.max_grant_days: dict[str, int] = raw["max_grant_days"]
        self.review_period_days = int(raw["review_period_days"])
        self.unused_grant_days = int(raw["unused_grant_days"])
        self.min_justification_chars = int(raw["min_justification_chars"])
        self.grantable_actions = set(raw["grantable_actions"])
        self.agent_denied = set(raw["agent_denied_actions"])
        self.sod_conflicts = [tuple(p) for p in raw["sod_conflicts"]]

    @classmethod
    def load(cls, path: Path | str | None = None) -> "RBACPolicy":
        return cls(yaml.safe_load(Path(path or POLICIES / "rbac.yaml").read_text(encoding="utf-8")))

    def max_days_for(self, resource: ResourceRef) -> int:
        return int(self.max_grant_days[(resource.classification or Classification.RESTRICTED).value])


class RBACEngine:
    def __init__(self, db: ControlPlaneDB, audit: AuditLog, auth: Authenticator,
                 policy: RBACPolicy | None = None, clock: Clock | None = None) -> None:
        self.db, self.audit, self.auth = db, audit, auth
        self.policy = policy or RBACPolicy.load()
        self.clock = clock or Clock()

    # ---- regras de papel -------------------------------------------------------------------
    def _role_match(self, principal: Principal, action: str, resource: ResourceRef) -> str | None:
        wanted = IMPLIES.get(action, (action,))
        for role in principal.roles:
            for rule in self.policy.roles.get(role, []):
                if rule["action"] not in wanted:
                    continue
                layers = rule.get("layers", ["*"])
                if "*" not in layers and resource.layer not in layers:
                    continue
                max_level = Classification(rule["max_classification"]).level
                if resource.effective_level > max_level:
                    continue
                if rule.get("owner_scope") and not self._in_scope(principal, resource):
                    continue
                return role
        return None

    @staticmethod
    def _in_scope(principal: Principal, resource: ResourceRef) -> bool:
        return bool((resource.data_owner and resource.data_owner in principal.teams)
                    or (resource.data_steward and resource.data_steward == principal.principal_id))

    def _grant_match(self, principal_id: str, action: str, resource: ResourceRef) -> str | None:
        now = iso(self.clock.now())
        wanted = IMPLIES.get(action, (action,))
        marks = ",".join("?" for _ in wanted)
        row = self.db.conn.execute(
            f"SELECT grant_id FROM access_grants WHERE principal_id=? AND asset_id=? AND status='ACTIVE' "
            f"AND expires_at > ? AND action IN ({marks}) ORDER BY expires_at DESC LIMIT 1",
            (principal_id, resource.asset_id, now, *wanted)).fetchone()
        return row["grant_id"] if row else None

    def _human_decision(self, principal: Principal, action: str, resource: ResourceRef,
                        *, use_grants: bool) -> tuple[bool, str, str]:
        role = self._role_match(principal, action, resource)
        if role:
            return True, f"permitido pelo papel {role}", f"role:{role}"
        if use_grants:
            grant = self._grant_match(principal.principal_id, action, resource)
            if grant:
                self.db.conn.execute("UPDATE access_grants SET last_used_at=? WHERE grant_id=?",
                                     (iso(self.clock.now()), grant))
                self.db.conn.commit()
                return True, f"permitido pela concessão temporária {grant}", f"grant:{grant}"
        return False, "nenhum papel ou concessão ativa cobre a ação (deny by default)", "deny_by_default"

    # ---- API pública ---------------------------------------------------------------------------
    def authorize(self, ctx: AuthContext, action: str, resource: ResourceRef,
                  *, correlation_id: str | None = None) -> Decision:
        correlation_id = correlation_id or self.audit.new_correlation_id()
        try:
            principal = self.auth.verify(ctx)
        except AuthError as exc:
            decision = Decision(False, f"autenticação inválida: {exc}", action, resource.asset_id,
                                ctx.principal_id, "invalid_context")
            self._audit(decision, correlation_id, roles=list(ctx.roles))
            return decision

        if principal.kind == "agent":
            decision = self._agent_decision(principal, action, resource)
        else:
            allowed, reason, via = self._human_decision(principal, action, resource, use_grants=True)
            decision = Decision(allowed, reason, action, resource.asset_id, principal.principal_id, via)
        self._audit(decision, correlation_id, roles=list(principal.roles),
                    on_behalf_of=principal.on_behalf_of)
        return decision

    def _agent_decision(self, agent: Principal, action: str, resource: ResourceRef) -> Decision:
        def deny(reason: str, via: str) -> Decision:
            return Decision(False, reason, action, resource.asset_id, agent.principal_id, via)

        if action in self.policy.agent_denied:
            return deny(f"agentes nunca executam {action}", "agent_denied_action")
        if not agent.on_behalf_of:
            return deny("agente sem humano representado", "agent_without_principal")
        own_ok, own_reason, _ = self._human_decision(agent, action, resource, use_grants=False)
        if not own_ok:
            return deny(f"papel do agente não cobre a ação ({own_reason})", "agent_role_limit")
        human = self.auth.principal_of(agent.on_behalf_of)
        h_ok, h_reason, h_via = self._human_decision(human, action, resource, use_grants=True)
        if not h_ok:
            return deny(f"humano representado ({human.principal_id}) não tem a permissão: {h_reason}",
                        "agent_exceeds_human")
        return Decision(True, f"interseção agente x {human.principal_id}", action, resource.asset_id,
                        agent.principal_id, f"agent_via:{h_via}")

    def _audit(self, decision: Decision, correlation_id: str, **extra: Any) -> None:
        self.audit.record(
            actor=decision.principal_id, action="authz.decision", resource=decision.resource,
            outcome="ALLOW" if decision.allowed else "DENY", correlation_id=correlation_id,
            requested_action=decision.action, via=decision.via, reason=decision.reason, **extra)

    # ---- utilidades de segregação de funções ----------------------------------------------------
    def sod_violations(self, identities: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        found = []
        for ident in identities.values():
            if ident["kind"] != "human":
                continue
            roles = set(ident["roles"])
            for a, b in self.policy.sod_conflicts:
                if a in roles and b in roles:
                    found.append({"principal": ident["id"], "conflict": [a, b]})
        return found

    def active_grants(self) -> list[dict[str, Any]]:
        now = iso(self.clock.now())
        rows = self.db.conn.execute(
            "SELECT * FROM access_grants WHERE status='ACTIVE' AND expires_at > ?", (now,)).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def days_between(start: str, end: str) -> float:
        return (parse_ts(end) - parse_ts(start)).total_seconds() / 86400
