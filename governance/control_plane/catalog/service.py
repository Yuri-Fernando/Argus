"""CatalogService: registro, consulta, atualização, pesquisa, filtro e validação de metadados.

Combina o provedor (descoberta) com os ativos registrados/atualizados localmente (SQLite;
a versão local vence a descoberta, e toda mudança é auditada). Escrita exige ``catalog.update``
no escopo do ativo. Provedores externos (Unity Catalog, OpenMetadata) são somente leitura.
"""
from __future__ import annotations

import json
import re
from typing import Any

from ..access.rbac import RBACEngine, ResourceRef
from ..audit import AuditLog
from ..clock import Clock
from ..domain import Asset, AssetType, Classification, GovernanceState, Issue
from ..security import AuthContext
from ..store import ControlPlaneDB
from .provider import CatalogProvider, ProviderUnavailable

_ID = re.compile(r"^[a-z0-9][a-z0-9_.\-]*$")
UPDATABLE = {"description", "domain", "data_owner", "data_steward", "technical_owner", "classification",
             "location", "retention_policy", "quality_sla", "access_policy", "columns", "upstream"}


class CatalogError(Exception):
    pass


class CatalogService:
    def __init__(self, provider: CatalogProvider, db: ControlPlaneDB, audit: AuditLog,
                 rbac: RBACEngine | None = None, clock: Clock | None = None) -> None:
        self.provider, self.db, self.audit, self.rbac = provider, db, audit, rbac
        self.clock = clock or Clock()

    # ---- leitura -----------------------------------------------------------------------------
    def _local_assets(self) -> dict[str, Asset]:
        rows = self.db.conn.execute("SELECT payload_json FROM catalog_assets").fetchall()
        return {a.asset_id: a for a in (Asset.from_dict(json.loads(r["payload_json"])) for r in rows)}

    def list_assets(self) -> list[Asset]:
        """Levanta ProviderUnavailable se o provedor não responde (nunca devolve vazio fingindo ok)."""
        merged = {a.asset_id: a for a in self.provider.list_assets()}
        merged.update(self._local_assets())
        return sorted(merged.values(), key=lambda a: a.asset_id)

    def get(self, asset_id: str) -> Asset | None:
        return next((a for a in self.list_assets() if a.asset_id == asset_id), None)

    def lookup(self, asset_id: str) -> Asset | None:
        """Versão tolerante para uso interno (RBAC): provedor indisponível => None, não crash."""
        try:
            return self.get(asset_id)
        except ProviderUnavailable:
            return self._local_assets().get(asset_id)

    def search(self, text: str) -> list[Asset]:
        q = text.strip().lower()
        hay = lambda a: " ".join([a.asset_id, a.name, a.description, a.domain or "",  # noqa: E731
                                  a.data_owner or "", " ".join(a.column_names)]).lower()
        return [a for a in self.list_assets() if q in hay(a)]

    def filter(self, *, domain: str | None = None, classification: str | None = None,
               state: str | None = None, asset_type: str | None = None,
               owner: str | None = None) -> list[Asset]:
        out = []
        for a in self.list_assets():
            if domain and a.domain != domain:
                continue
            if classification and (a.classification.value if a.classification else None) != classification:
                continue
            if state and a.state.value != state:
                continue
            if asset_type and a.asset_type.value != asset_type:
                continue
            if owner and a.data_owner != owner:
                continue
            out.append(a)
        return out

    # ---- validação / pendências -----------------------------------------------------------------
    @staticmethod
    def validate(asset: Asset) -> list[Issue]:
        issues: list[Issue] = []
        add = lambda code, msg, sev="warning": issues.append(Issue(code, msg, sev, asset.asset_id))  # noqa: E731
        if not _ID.match(asset.asset_id):
            add("INVALID_ID", "identificador deve ser minúsculo (a-z, 0-9, _ . -)", "error")
        if not asset.data_owner:
            add("NO_OWNER", "sem Data Owner: não pode ser considerado governado", "error")
        if not asset.data_steward:
            add("NO_STEWARD", "sem Data Steward")
        if asset.classification is None:
            add("NO_CLASSIFICATION", "sem classificação de sensibilidade")
        if asset.asset_type is not AssetType.REFERENCE:
            if not asset.description:
                add("NO_DESCRIPTION", "sem descrição")
            if not asset.columns:
                add("NO_SCHEMA", "sem schema/colunas")
            if not asset.retention_policy:
                add("NO_RETENTION", "sem política de retenção")
            if not asset.technical_owner:
                add("NO_TECHNICAL_OWNER", "sem responsável técnico")
        if asset.asset_type is AssetType.DATA_PRODUCT and not asset.quality_sla.get("freshness"):
            add("NO_FRESHNESS_SLA", "Data Product sem SLA de freshness")
        return issues

    def pending(self) -> list[dict[str, Any]]:
        return [{"asset_id": a.asset_id, "state": a.state.value, "missing": a.missing_governance(),
                 "type": a.asset_type.value}
                for a in self.list_assets() if a.state is not GovernanceState.GOVERNED]

    def coverage(self) -> dict[str, Any]:
        assets = [a for a in self.list_assets()]
        total = len(assets)
        pct = lambda n: None if total == 0 else round(100 * n / total, 1)  # noqa: E731
        return {"total": total,
                "with_owner": sum(1 for a in assets if a.data_owner),
                "with_steward": sum(1 for a in assets if a.data_steward),
                "with_classification": sum(1 for a in assets if a.classification),
                "governed": sum(1 for a in assets if a.state is GovernanceState.GOVERNED),
                "pct_governed": pct(sum(1 for a in assets if a.state is GovernanceState.GOVERNED))}

    # ---- escrita (somente catálogo local; auditada) ----------------------------------------------------
    def _authorize_write(self, ctx: AuthContext, asset: Asset, corr: str) -> None:
        if self.rbac is None:
            raise CatalogError("escrita no catálogo exige o motor RBAC configurado")
        decision = self.rbac.authorize(ctx, "catalog.update", ResourceRef.from_asset(asset),
                                       correlation_id=corr)
        if not decision.allowed:
            raise CatalogError(f"NOT_ALLOWED: {decision.reason}")

    def _save(self, asset: Asset) -> None:
        asset = asset.with_changes(last_updated=self.clock.now_iso())
        self.db.conn.execute(
            "INSERT INTO catalog_assets (asset_id, payload_json, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(asset_id) DO UPDATE SET payload_json=excluded.payload_json, "
            "updated_at=excluded.updated_at",
            (asset.asset_id, json.dumps(asset.to_dict(), ensure_ascii=False), self.clock.now_iso()))
        self.db.conn.commit()

    def register_asset(self, ctx: AuthContext, asset: Asset) -> Asset:
        corr = self.audit.new_correlation_id()
        errors = [i for i in self.validate(asset) if i.severity == "error"]
        if errors:
            raise CatalogError("; ".join(f"{i.code}: {i.message}" for i in errors))
        existing = self.lookup(asset.asset_id)
        if existing is not None and existing.asset_type is not AssetType.REFERENCE:
            raise CatalogError(f"ativo já registrado: {asset.asset_id} (use update_asset)")
        self._authorize_write(ctx, asset, corr)
        self._save(asset)
        self.audit.record(actor=ctx.principal_id, action="catalog.registered", resource=asset.asset_id,
                          outcome="OK", correlation_id=corr, state=asset.state.value,
                          missing=asset.missing_governance())
        return self.get(asset.asset_id)  # type: ignore[return-value]

    def update_asset(self, ctx: AuthContext, asset_id: str, **changes: Any) -> Asset:
        corr = self.audit.new_correlation_id()
        current = self.lookup(asset_id)
        if current is None:
            raise CatalogError(f"ativo desconhecido: {asset_id}")
        bad = set(changes) - UPDATABLE
        if bad:
            raise CatalogError(f"campos não atualizáveis: {sorted(bad)}")
        if "classification" in changes:
            changes["classification"] = Classification.parse(changes["classification"])
        updated = current.with_changes(**changes)
        self._authorize_write(ctx, current, corr)
        self._save(updated)
        self.audit.record(actor=ctx.principal_id, action="catalog.updated", resource=asset_id,
                          outcome="OK", correlation_id=corr, changed=sorted(changes),
                          state_before=current.state.value, state_after=updated.state.value)
        return self.get(asset_id)  # type: ignore[return-value]
