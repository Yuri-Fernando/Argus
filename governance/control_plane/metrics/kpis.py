"""KPIs de governança com numerador, denominador, janela e origem explícitos.

Regra: sem dados suficientes o KPI é ``N/A`` — nunca um número fabricado. Cada KPI informa de
onde vem (serviço/tabela), de qual universo (denominador) e em qual janela.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

from ..access.lifecycle import AccessService
from ..access.rbac import RBACEngine
from ..ai_inventory.inventory import AIInventory
from ..catalog.service import CatalogService
from ..domain import AssetType
from ..lineage.graph import LineageGraph
from ..quality.incidents import IncidentService
from ..quality.policy import QualityMonitor

NA = "N/A"


@dataclass
class KPI:
    kpi_id: str
    name: str
    numerator: float | None
    denominator: float | None
    value: Any
    unit: str
    window: str
    source: str
    status: str                       # OK | N/A
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _ratio(kpi_id: str, name: str, num: int, den: int, window: str, source: str, note: str = "") -> KPI:
    if den == 0:
        return KPI(kpi_id, name, num, den, NA, "%", window, source, NA, "denominador zero: sem dados")
    return KPI(kpi_id, name, num, den, round(100 * num / den, 1), "%", window, source, "OK", note)


class KPIEngine:
    def __init__(self, catalog: CatalogService, graph: LineageGraph, monitor: QualityMonitor,
                 incidents: IncidentService, access: AccessService, rbac: RBACEngine,
                 ai: AIInventory, showback: dict[str, Any] | None = None) -> None:
        self.catalog, self.graph, self.monitor, self.incidents = catalog, graph, monitor, incidents
        self.access, self.rbac, self.ai, self.showback = access, rbac, ai, showback

    def compute(self) -> list[KPI]:
        assets = self.catalog.list_assets()
        total = len(assets)
        window_now = "estado atual do catálogo"
        k: list[KPI] = [
            _ratio("owner_coverage", "Ativos com Data Owner", sum(1 for a in assets if a.data_owner), total,
                   window_now, "catalog.list_assets (todos os ativos, inclusive referenciados)"),
            _ratio("steward_coverage", "Ativos com Data Steward", sum(1 for a in assets if a.data_steward), total,
                   window_now, "catalog.list_assets"),
            _ratio("classification_coverage", "Ativos com classificação de sensibilidade",
                   sum(1 for a in assets if a.classification), total, window_now, "catalog.list_assets"),
            _ratio("contract_coverage", "Ativos com contrato de dados",
                   sum(1 for a in assets if a.asset_type is not AssetType.REFERENCE), total, window_now,
                   "contratos em data_quality/ e data-platform/ (referências sem contrato contam no denominador)"),
        ]
        cov = self.graph.coverage()
        k.append(_ratio("lineage_coverage", "Ativos catalogados com lineage (qualquer proveniência)",
                        cov["with_any_lineage"], cov["catalogued_assets"], window_now,
                        "LineageGraph (observed+declared+inferred+unknown)"))
        k.append(_ratio("lineage_observed_coverage", "Ativos catalogados com lineage OBSERVADO",
                        cov["with_observed_lineage"], cov["catalogued_assets"], window_now,
                        "eventos OpenLineage emitidos pelo pipeline"))

        observed = self.monitor.datasets()
        window = f"{self.monitor.policy.window_days} dias"
        m = self.incidents.metrics()
        if not observed:
            k.append(KPI("open_incidents", "Incidentes de qualidade abertos", None, None, NA, "count", window,
                         "incidents", NA, "sem avaliações de qualidade registradas"))
            k.append(KPI("mttr", "Tempo médio de resolução", None, None, NA, "min", window, "incidents", NA,
                         "sem avaliações de qualidade registradas"))
            k.append(KPI("sla_violations", "Datasets com SLO de qualidade violado", None, None, NA, "datasets",
                         window, "quality_observations", NA, "sem avaliações de qualidade registradas"))
        else:
            k.append(KPI("open_incidents", "Incidentes de qualidade abertos", m["open"], m["total"], m["open"],
                         "count", window, "incidents (status != CLOSED)", "OK"))
            k.append(KPI("mttr", "Tempo médio de resolução (MTTR)", m["resolved"], m["total"],
                         m["mttr_minutes"] if m["mttr_minutes"] is not None else NA, "min", window,
                         "incidents (detected_at -> resolved_at)",
                         "OK" if m["mttr_minutes"] is not None else NA,
                         "" if m["mttr_minutes"] is not None else "nenhum incidente resolvido ainda"))
            slis = [self.monitor.sli(d) for d in observed]
            violated = sum(1 for s in slis if s["status"] == "VIOLATED")
            k.append(KPI("sla_violations", "Datasets com SLO de qualidade violado", violated, len(slis),
                         violated, "datasets", window,
                         "quality_observations (SLI = aprovadas/executadas vs alvo da política)", "OK"))

        grants = self.rbac.db.conn.execute("SELECT COUNT(*) FROM access_grants").fetchone()[0]
        pending_req = self.rbac.db.conn.execute(
            "SELECT COUNT(*) FROM access_requests WHERE status='PENDING'").fetchone()[0]
        review_due = len(self.access.reviews_due())
        expired = self.rbac.db.conn.execute(
            "SELECT COUNT(*) FROM access_grants WHERE status='EXPIRED'").fetchone()[0]
        if grants + pending_req == 0:
            k.append(KPI("access_attention", "Acessos expirados ou pendentes de revisão", None, None, NA, "count",
                         window_now, "access_grants/access_requests", NA, "nenhuma solicitação ou concessão"))
        else:
            k.append(KPI("access_attention", "Acessos expirados, em revisão vencida ou solicitações pendentes",
                         expired + review_due + pending_req, grants + pending_req, expired + review_due + pending_req,
                         "count", window_now, "access_grants + access_requests", "OK"))

        if self.showback is None:
            k.append(KPI("cost_per_data_product", "Custo por Data Product", None, None, NA, "USD", "mês", "finops",
                         NA, "sem fonte de billing configurada"))
        else:
            k.append(KPI("cost_per_data_product", "Custo SINTÉTICO por Data Product (observado+estimado)", None, None,
                         {p: str(sum((Decimal(x) for x in v.values()), Decimal(0)))
                          for p, v in self.showback["by_data_product"].items()},
                         "USD (sintético)", self.showback["month"], f"finops:{self.showback['source']}", "OK",
                         "valores sintéticos; não são gasto real"))

        cat = self.ai.coverage(assets)
        k.append(_ratio("ai_inventory_coverage", "Data Products com consumidor de IA inventariado",
                        cat["with_ai_consumer_inventoried"], cat["data_products"], window_now, "ai_inventory"))
        k.append(_ratio("ai_review_overdue", "Modelos com revisão vencida", cat["overdue_reviews"], cat["systems"],
                        window_now, "ai_inventory.review_date"))
        return k
