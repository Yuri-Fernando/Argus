"""Inventário de sistemas de IA (preditivos e generativos) sobre os Data Products do Argus.

Reutilização sem cópia: AegisLLM, ThemisAI e RiskCredit entram por contrato tipado
(``ExternalAIGovernanceSource`` / ``JsonAIInventoryAdapter``), nunca por importação de código.

Autoridade: agentes de IA podem apontar inconsistências e sugerir texto; **aprovar** um sistema é
ação humana (``ai.approve``) e agentes nunca a executam (ver ``agent_denied_actions``).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

import yaml

from ..access.rbac import RBACEngine, ResourceRef
from ..audit import AuditLog
from ..clock import Clock, parse_ts
from ..domain import Asset, Classification, Issue
from ..security import AuthContext
from ..store import ControlPlaneDB

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "ai_systems.yaml"
RISK_CLASSES = ("minimal", "limited", "high")
REQUIRED_GENERATIVE = ("model", "provider", "rag_sources", "authorized_tools", "data_classification_max",
                       "prompt_retention_days", "leakage_controls", "human_approval_process")


@dataclass(frozen=True)
class AISystem:
    system_id: str
    version: str
    system_type: str                      # predictive | generative
    purpose: str
    technical_owner: str
    business_owner: str
    source_datasets: tuple[str, ...]
    risk_class: str
    approval_status: str                  # PENDING | APPROVED | REJECTED
    review_date: str
    model_card: dict[str, Any] = field(default_factory=dict)
    monitoring_evidence: tuple[dict[str, Any], ...] = ()
    generative: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "AISystem":
        return cls(
            system_id=d["system_id"], version=str(d.get("version", "")), system_type=d["system_type"],
            purpose=d.get("purpose", ""), technical_owner=d.get("technical_owner", ""),
            business_owner=d.get("business_owner", ""), source_datasets=tuple(d.get("source_datasets", [])),
            risk_class=d.get("risk_class", ""), approval_status=d.get("approval_status", "PENDING"),
            review_date=str(d.get("review_date", "")), model_card=dict(d.get("model_card") or {}),
            monitoring_evidence=tuple(d.get("monitoring_evidence") or ()), generative=d.get("generative"))

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["source_datasets"] = list(self.source_datasets)
        data["monitoring_evidence"] = list(self.monitoring_evidence)
        return data


class ExternalAIGovernanceSource(Protocol):
    """Contrato para importar inventários de outros projetos (AegisLLM, ThemisAI, RiskCredit)."""

    name: str

    def systems(self) -> list[AISystem]: ...


class JsonAIInventoryAdapter:
    """Importa um JSON exportado por outro projeto no schema de ``AISystem`` (sem acoplamento)."""

    def __init__(self, path: Path | str, name: str = "external-json") -> None:
        self.path, self.name = Path(path), name

    def systems(self) -> list[AISystem]:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return [AISystem.from_dict(s) for s in data["systems"]]


class AIInventory:
    def __init__(self, db: ControlPlaneDB, audit: AuditLog, rbac: RBACEngine,
                 asset_lookup: Callable[[str], Asset | None], clock: Clock | None = None,
                 systems: list[AISystem] | None = None) -> None:
        self.db, self.audit, self.rbac, self.asset_lookup = db, audit, rbac, asset_lookup
        self.clock = clock or Clock()
        self._systems = systems if systems is not None else self.load_fixture()

    @staticmethod
    def load_fixture(path: Path | str | None = None) -> list[AISystem]:
        raw = yaml.safe_load(Path(path or FIXTURE).read_text(encoding="utf-8"))
        return [AISystem.from_dict(s) for s in raw["systems"]]

    def import_from(self, source: ExternalAIGovernanceSource) -> int:
        known = {s.system_id for s in self._systems}
        added = [s for s in source.systems() if s.system_id not in known]
        self._systems.extend(added)
        self.audit.record(actor="system:ai-import", action="ai.imported", resource=source.name,
                          outcome="OK", added=[s.system_id for s in added])
        return len(added)

    # ---- consulta ---------------------------------------------------------------------------------
    def systems(self) -> list[AISystem]:
        return sorted(self._systems, key=lambda s: s.system_id)

    def effective_status(self, system: AISystem) -> str:
        row = self.db.conn.execute("SELECT status FROM ai_approvals WHERE system_id=? ORDER BY id DESC LIMIT 1",
                                   (system.system_id,)).fetchone()
        return row["status"] if row else system.approval_status

    def consumers_map(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for s in self.systems():
            for d in s.source_datasets:
                out.setdefault(d, []).append(s.system_id)
        return out

    # ---- validação --------------------------------------------------------------------------------
    def validate(self, system: AISystem) -> list[Issue]:
        issues: list[Issue] = []
        add = lambda code, msg, sev="warning": issues.append(Issue(code, msg, sev, system.system_id))  # noqa: E731
        if system.system_type not in ("predictive", "generative"):
            add("INVALID_TYPE", "tipo deve ser predictive ou generative", "error")
        if system.risk_class not in RISK_CLASSES:
            add("INVALID_RISK_CLASS", f"classe de risco deve ser uma de {RISK_CLASSES}", "error")
        for field_name in ("technical_owner", "business_owner", "purpose", "version"):
            if not getattr(system, field_name):
                add(f"NO_{field_name.upper()}", f"campo obrigatório ausente: {field_name}", "error")
        if not system.source_datasets:
            add("NO_SOURCE_DATASET", "sem dataset de origem declarado", "error")
        for ref in system.source_datasets:
            if self.asset_lookup(ref) is None:
                add("UNKNOWN_DATASET", f"dataset de origem não catalogado: {ref}", "error")
        card = system.model_card
        if not card or not card.get("intended_use") or not card.get("limitations"):
            add("INCOMPLETE_MODEL_CARD", "Model Card sem finalidade e/ou limitações")
        if not system.monitoring_evidence:
            add("NO_MONITORING_EVIDENCE", "sem evidência de monitoramento")
        if system.review_date and parse_ts(system.review_date) < self.clock.now():
            add("REVIEW_OVERDUE", f"revisão vencida em {system.review_date}")
        status = self.effective_status(system)
        if status == "APPROVED" and system.risk_class == "high" and not system.monitoring_evidence:
            add("HIGH_RISK_APPROVED_WITHOUT_MONITORING", "alto risco aprovado sem monitoramento")
        if system.system_type == "generative":
            gen = system.generative or {}
            for key in REQUIRED_GENERATIVE:
                if gen.get(key) in (None, "", []):
                    add(f"GEN_MISSING_{key.upper()}", f"IA generativa sem {key}", "error")
            real = self._max_classification(list(system.source_datasets) + list(gen.get("rag_sources", [])))
            declared = Classification.parse(gen.get("data_classification_max"))
            if real is not None and declared is not None and declared.level < real.level:
                add("DECLARED_CLASSIFICATION_BELOW_ACTUAL",
                    f"declara acesso a dados até {declared.value}, mas as fontes chegam a {real.value}", "error")
            if any(self.asset_lookup(r) is None for r in gen.get("rag_sources", [])):
                add("UNKNOWN_RAG_SOURCE", "fonte de RAG não catalogada", "error")
        return issues

    def _max_classification(self, ids: list[str]) -> Classification | None:
        levels = []
        for i in ids:
            a = self.asset_lookup(i)
            if a is not None:
                levels.append(a.classification or Classification.RESTRICTED)   # sem classificação = pior caso
        return max(levels, key=lambda c: c.level) if levels else None

    def review(self) -> list[dict[str, Any]]:
        return [{"system_id": s.system_id, "status": self.effective_status(s),
                 "issues": [i.to_dict() for i in self.validate(s)]} for s in self.systems()]

    # ---- aprovação humana --------------------------------------------------------------------------
    def decide(self, ctx: AuthContext, system_id: str, approve: bool, note: str) -> dict[str, Any]:
        corr = self.audit.new_correlation_id()
        system = next((s for s in self._systems if s.system_id == system_id), None)
        if system is None:
            raise KeyError(system_id)
        resource = ResourceRef(f"ai:{system_id}", "unknown", None, None, None)
        decision = self.rbac.authorize(ctx, "ai.approve", resource, correlation_id=corr)
        if not decision.allowed:
            raise PermissionError(decision.reason)
        blockers = [i for i in self.validate(system) if i.severity == "error"]
        if approve and blockers:
            raise ValueError("aprovação bloqueada: " + "; ".join(i.code for i in blockers))
        if not note.strip():
            raise ValueError("aprovação exige nota de evidência")
        status = "APPROVED" if approve else "REJECTED"
        self.db.conn.execute("INSERT INTO ai_approvals (system_id, status, decided_by, decided_at, note) "
                             "VALUES (?,?,?,?,?)", (system_id, status, ctx.principal_id, self.clock.now_iso(), note))
        self.db.conn.commit()
        self.audit.record(actor=ctx.principal_id, action="ai.decision", resource=f"ai:{system_id}",
                          outcome=status, correlation_id=corr, note=note)
        return {"system_id": system_id, "status": status, "decided_by": ctx.principal_id}

    def coverage(self, catalog_assets: list[Asset]) -> dict[str, Any]:
        """Cobertura do inventário: Data Products consumidos por ao menos um sistema de IA inventariado."""
        consumed = set(self.consumers_map())
        products = [a for a in catalog_assets if a.asset_type.value == "data_product"]
        return {"data_products": len(products),
                "with_ai_consumer_inventoried": sum(1 for p in products if p.asset_id in consumed),
                "systems": len(self._systems),
                "overdue_reviews": sum(1 for s in self._systems if s.review_date and parse_ts(s.review_date) < self.clock.now())}
