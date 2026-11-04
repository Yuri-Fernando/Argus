"""Fachada que liga todos os serviços do control plane (composition root)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .access.lifecycle import AccessService
from .access.rbac import RBACEngine, RBACPolicy
from .ai_inventory.inventory import AIInventory
from .audit import AuditLog
from .catalog.local import LocalCatalogProvider
from .catalog.provider import CatalogProvider
from .catalog.service import CatalogService
from .clock import Clock, sequential_ids
from .finops.showback import BillingSource, ShowbackReport, SyntheticBillingSource
from .lineage.graph import LineageGraph, load_events_jsonl, load_events_sqlite
from .metrics.kpis import KPI, KPIEngine
from .quality.incidents import IncidentService
from .quality.policy import QualityMonitor, QualityPolicy
from .security import Authenticator
from .store import ControlPlaneDB

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "data" / "governance" / "control_plane.db"
DEFAULT_LINEAGE_DB = ROOT / "data" / "lakehouse" / "lineage.db"
DEFAULT_LINEAGE_JSONL = ROOT / "data" / "lakehouse" / "lineage" / "events.jsonl"


class ControlPlane:
    def __init__(self, db_path: str | Path = DEFAULT_DB, *, clock: Clock | None = None,
                 provider: CatalogProvider | None = None, signing_key: bytes | None = None,
                 identities_path: Path | str | None = None, billing: BillingSource | None = None,
                 lineage_events: list[dict[str, Any]] | None = None, deterministic_ids: bool = False) -> None:
        self.clock = clock or Clock()
        self.db = ControlPlaneDB(db_path)
        self.audit = AuditLog(self.db, self.clock, sequential_ids("corr") if deterministic_ids else None)
        self.auth = Authenticator.from_yaml(identities_path, signing_key)
        self.rbac = RBACEngine(self.db, self.audit, self.auth, RBACPolicy.load(), self.clock)
        self.catalog = CatalogService(provider or LocalCatalogProvider(), self.db, self.audit, self.rbac, self.clock)
        self.access = AccessService(self.db, self.audit, self.rbac, self.auth, self.catalog.lookup, self.clock)
        self.quality_policy = QualityPolicy.load()
        self.monitor = QualityMonitor(self.db, self.quality_policy, self.clock)
        self.lineage_events: list[dict[str, Any]] = list(lineage_events or [])
        self.ai = AIInventory(self.db, self.audit, self.rbac, self.catalog.lookup, self.clock)
        self.incidents = IncidentService(self.db, self.audit, self.rbac, self.auth, self.quality_policy,
                                         self.catalog.lookup, self.build_graph, self.clock)
        self.billing = billing or SyntheticBillingSource()

    # ---- grafo (indexador sobre eventos + catálogo; não substitui a persistência original) -------------
    def build_graph(self) -> LineageGraph:
        graph = LineageGraph().add_openlineage_events(self.lineage_events)
        graph.add_assets(self.catalog.list_assets())
        graph.add_ai_consumers(self.ai.consumers_map())
        return graph

    def load_default_lineage_events(self) -> int:
        """Carrega os eventos reais já emitidos pelo pipeline (SQLite, senão JSONL), se existirem."""
        events: list[dict[str, Any]] = []
        if DEFAULT_LINEAGE_DB.exists():
            events = load_events_sqlite(DEFAULT_LINEAGE_DB)
        elif DEFAULT_LINEAGE_JSONL.exists():
            events = load_events_jsonl(DEFAULT_LINEAGE_JSONL)
        self.lineage_events.extend(events)
        return len(events)

    # ---- visões consolidadas ----------------------------------------------------------------------------
    def showback(self, month: str) -> dict[str, Any]:
        return ShowbackReport(self.billing).monthly(month)

    def kpis(self, month: str | None = None) -> list[KPI]:
        return KPIEngine(self.catalog, self.build_graph(), self.monitor, self.incidents, self.access,
                         self.rbac, self.ai, self.showback(month) if month else None).compute()

    def close(self) -> None:
        self.db.close()


__all__ = ["ControlPlane"]
