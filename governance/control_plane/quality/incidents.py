"""Gestão de incidentes de qualidade.

Ciclo: ``DETECTED -> TRIAGED -> ASSIGNED -> MITIGATING -> RESOLVED -> CLOSED``; reabertura
(RESOLVED/CLOSED -> TRIAGED) exige motivo e é contada. Cada transição é auditada, registra quem
agiu e exige o campo que a justifica (responsável para ASSIGNED, ação corretiva para RESOLVED).

Autoridade: a detecção automática é uma rotina de sistema; qualquer mudança de estado exige um
humano com ``incident.manage`` no escopo do ativo. Agentes de IA podem sugerir, não transitar.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from ..access.rbac import RBACEngine, ResourceRef
from ..audit import AuditLog
from ..clock import Clock, parse_ts
from ..domain import Asset
from ..lineage.graph import LineageGraph
from ..security import AuthContext, Authenticator
from ..store import ControlPlaneDB
from .policy import Observation, QualityPolicy

STATES = ["DETECTED", "TRIAGED", "ASSIGNED", "MITIGATING", "RESOLVED", "CLOSED"]
FORWARD = {s: STATES[i + 1] for i, s in enumerate(STATES[:-1])}
SYSTEM = "system:quality-monitor"


class IncidentError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class IncidentService:
    def __init__(self, db: ControlPlaneDB, audit: AuditLog, rbac: RBACEngine, auth: Authenticator,
                 policy: QualityPolicy, asset_lookup: Callable[[str], Asset | None],
                 graph_provider: Callable[[], LineageGraph], clock: Clock | None = None) -> None:
        self.db, self.audit, self.rbac, self.auth = db, audit, rbac, auth
        self.policy, self.asset_lookup, self.graph_provider = policy, asset_lookup, graph_provider
        self.clock = clock or Clock()
        self._n = 0

    def _new_id(self) -> str:
        self._n += 1
        return f"INC-{self._n:04d}"

    # ---- detecção (rotina de sistema) --------------------------------------------------------------
    def open_from_observations(self, observations: list[Observation]) -> list[dict[str, Any]]:
        """Cria (ou atualiza) um incidente por violação; sem duplicar incidente aberto."""
        out = []
        for obs in observations:
            if obs.passed:
                continue
            existing = self.db.conn.execute(
                "SELECT * FROM incidents WHERE dataset=? AND rule=? AND status != 'CLOSED'",
                (obs.dataset, obs.rule)).fetchone()
            if existing:
                self._append_evidence(existing["incident_id"], obs)
                out.append(self.get(existing["incident_id"]))
                continue
            out.append(self._create(obs))
        return out

    def _create(self, obs: Observation) -> dict[str, Any]:
        corr = self.audit.new_correlation_id()
        asset = self.asset_lookup(obs.dataset)
        impact = self.graph_provider().propagate_alert(obs.dataset)
        incident_id = self._new_id()
        evidence = [{"observed_at": obs.observed_at, "value": obs.value, "threshold": obs.threshold,
                     **obs.evidence}]
        self.db.conn.execute(
            "INSERT INTO incidents (incident_id, dataset, rule, severity, status, detected_at, owner, "
            "steward, evidence_json, impact_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (incident_id, obs.dataset, obs.rule, obs.severity, "DETECTED", self.clock.now_iso(),
             asset.data_owner if asset else None, asset.data_steward if asset else None,
             json.dumps(evidence, default=str), json.dumps(impact, default=str)))
        self.db.conn.execute(
            "INSERT INTO incident_events (incident_id, ts, actor, from_status, to_status, note) "
            "VALUES (?,?,?,?,?,?)",
            (incident_id, self.clock.now_iso(), SYSTEM, None, "DETECTED",
             f"regra {obs.rule} violada (valor={obs.value}, limite={obs.threshold})"))
        self.db.conn.commit()
        self.audit.record(actor=SYSTEM, action="incident.detected", resource=obs.dataset,
                          outcome="DETECTED", correlation_id=corr, incident_id=incident_id,
                          rule=obs.rule, severity=obs.severity,
                          downstream=[d["asset_id"] for d in impact["downstream"]])
        return self.get(incident_id)

    def _append_evidence(self, incident_id: str, obs: Observation) -> None:
        row = self.db.conn.execute("SELECT evidence_json FROM incidents WHERE incident_id=?",
                                   (incident_id,)).fetchone()
        evidence = json.loads(row["evidence_json"])
        evidence.append({"observed_at": obs.observed_at, "value": obs.value, "threshold": obs.threshold,
                         **obs.evidence})
        self.db.conn.execute("UPDATE incidents SET evidence_json=? WHERE incident_id=?",
                             (json.dumps(evidence, default=str), incident_id))
        self.db.conn.commit()

    # ---- transições (humanos com incident.manage) --------------------------------------------------
    def transition(self, ctx: AuthContext, incident_id: str, to_status: str, note: str,
                   *, assignee: str | None = None, corrective_action: str | None = None) -> dict[str, Any]:
        corr = self.audit.new_correlation_id()
        inc = self.get(incident_id)
        asset = self.asset_lookup(inc["dataset"])
        resource = (ResourceRef.from_asset(asset) if asset else
                    ResourceRef(inc["dataset"], "unknown", None, inc["owner"], inc["steward"]))
        decision = self.rbac.authorize(ctx, "incident.manage", resource, correlation_id=corr)
        if not decision.allowed:
            raise IncidentError("NOT_ALLOWED", decision.reason)
        if to_status not in STATES:
            raise IncidentError("UNKNOWN_STATE", to_status)
        if FORWARD.get(inc["status"]) != to_status:
            raise IncidentError("INVALID_TRANSITION", f"{inc['status']} -> {to_status} não é permitido")
        if not note.strip():
            raise IncidentError("NOTE_REQUIRED", "toda transição exige uma nota")
        fields: dict[str, Any] = {"status": to_status}
        if to_status == "ASSIGNED":
            if not assignee or self.auth.known(assignee) is None:
                raise IncidentError("ASSIGNEE_REQUIRED", "responsável deve ser uma identidade conhecida")
            fields["assignee"] = assignee
        if to_status == "RESOLVED":
            if not (corrective_action or "").strip():
                raise IncidentError("CORRECTIVE_ACTION_REQUIRED", "registre a ação corretiva")
            fields.update(corrective_action=corrective_action, resolved_at=self.clock.now_iso())
        if to_status == "CLOSED":
            fields["closed_at"] = self.clock.now_iso()
        self._apply(incident_id, inc["status"], fields, ctx.principal_id, note)
        self.audit.record(actor=ctx.principal_id, action="incident.transition", resource=inc["dataset"],
                          outcome=to_status, correlation_id=corr, incident_id=incident_id,
                          from_status=inc["status"], note=note, assignee=assignee,
                          corrective_action=corrective_action)
        return self.get(incident_id)

    def reopen(self, ctx: AuthContext, incident_id: str, reason: str) -> dict[str, Any]:
        corr = self.audit.new_correlation_id()
        inc = self.get(incident_id)
        if inc["status"] not in ("RESOLVED", "CLOSED"):
            raise IncidentError("NOT_REOPENABLE", f"incidente está {inc['status']}")
        if len(reason.strip()) < 10:
            raise IncidentError("REASON_REQUIRED", "reabertura exige motivo documentado")
        asset = self.asset_lookup(inc["dataset"])
        resource = (ResourceRef.from_asset(asset) if asset else
                    ResourceRef(inc["dataset"], "unknown", None, inc["owner"], inc["steward"]))
        decision = self.rbac.authorize(ctx, "incident.manage", resource, correlation_id=corr)
        if not decision.allowed:
            raise IncidentError("NOT_ALLOWED", decision.reason)
        self._apply(incident_id, inc["status"],
                    {"status": "TRIAGED", "resolved_at": None, "closed_at": None,
                     "reopen_count": inc["reopen_count"] + 1}, ctx.principal_id, f"REABERTO: {reason}")
        self.audit.record(actor=ctx.principal_id, action="incident.reopened", resource=inc["dataset"],
                          outcome="TRIAGED", correlation_id=corr, incident_id=incident_id, reason=reason)
        return self.get(incident_id)

    def _apply(self, incident_id: str, from_status: str, fields: dict[str, Any], actor: str, note: str) -> None:
        sets = ", ".join(f"{k}=?" for k in fields)
        self.db.conn.execute(f"UPDATE incidents SET {sets} WHERE incident_id=?",
                             (*fields.values(), incident_id))
        self.db.conn.execute(
            "INSERT INTO incident_events (incident_id, ts, actor, from_status, to_status, note) "
            "VALUES (?,?,?,?,?,?)",
            (incident_id, self.clock.now_iso(), actor, from_status, fields["status"], note))
        self.db.conn.commit()

    # ---- escalonamento e consulta ------------------------------------------------------------------
    def escalate_due(self) -> list[str]:
        """Escala ao Owner incidentes sem responsável além do prazo da severidade."""
        now = self.clock.now()
        escalated = []
        for r in self.db.conn.execute(
                "SELECT * FROM incidents WHERE status IN ('DETECTED','TRIAGED') AND escalated=0").fetchall():
            limit = self.policy.escalation_minutes(r["severity"])
            if (now - parse_ts(r["detected_at"])).total_seconds() / 60 >= limit:
                self.db.conn.execute("UPDATE incidents SET escalated=1 WHERE incident_id=?", (r["incident_id"],))
                self.audit.record(actor=SYSTEM, action="incident.escalated", resource=r["dataset"],
                                  outcome="ESCALATED", incident_id=r["incident_id"], to=r["owner"],
                                  after_minutes=limit)
                escalated.append(r["incident_id"])
        self.db.conn.commit()
        return escalated

    def get(self, incident_id: str) -> dict[str, Any]:
        row = self.db.conn.execute("SELECT * FROM incidents WHERE incident_id=?", (incident_id,)).fetchone()
        if row is None:
            raise IncidentError("UNKNOWN_INCIDENT", incident_id)
        data = dict(row)
        data["evidence"] = json.loads(data.pop("evidence_json"))
        data["impact"] = json.loads(data.pop("impact_json"))
        end = data["resolved_at"] or self.clock.now_iso()
        data["duration_minutes"] = round((parse_ts(end) - parse_ts(data["detected_at"])).total_seconds() / 60, 1)
        return data

    def list(self, *, status: str | None = None, dataset: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT incident_id FROM incidents WHERE 1=1", []
        if status:
            sql += " AND status=?"
            args.append(status)
        if dataset:
            sql += " AND dataset=?"
            args.append(dataset)
        return [self.get(r[0]) for r in self.db.conn.execute(sql + " ORDER BY incident_id", args)]

    def history(self, incident_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.conn.execute(
            "SELECT ts, actor, from_status, to_status, note FROM incident_events WHERE incident_id=? "
            "ORDER BY id", (incident_id,))]

    def metrics(self) -> dict[str, Any]:
        incidents = self.list()
        open_ = [i for i in incidents if i["status"] != "CLOSED"]
        resolved = [i for i in incidents if i["resolved_at"]]
        mttr = (round(sum(i["duration_minutes"] for i in resolved) / len(resolved), 1) if resolved else None)
        return {"total": len(incidents), "open": len(open_), "resolved": len(resolved),
                "mttr_minutes": mttr, "reopened": sum(1 for i in incidents if i["reopen_count"]),
                "escalated": sum(1 for i in incidents if i["escalated"])}


__all__ = ["IncidentService", "IncidentError", "STATES"]
