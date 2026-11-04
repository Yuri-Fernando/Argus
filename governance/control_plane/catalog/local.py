"""LocalCatalogProvider: descobre ativos a partir do que já existe no repositório (offline).

Fontes (reutilizadas, não duplicadas):
- ``data_quality/contracts/definitions/*.yaml`` -> tabelas Silver (schema, SLA de volume/nulos, owner);
- ``data-platform/data-products/*/contract.yaml`` -> Data Products (domínio, owner, SLA, schema,
  regras de qualidade, upstream, classificação, mascaramento);
- ``policies/catalog_metadata.yaml`` -> steward, classificação das Silver, retenção, responsável técnico.

Nomes citados em ``upstream`` que não têm contrato viram ativos ``reference`` sem owner
(estado UNOWNED): aparecem como pendência, não como governados.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from ..domain import Asset, AssetType, Classification
from .provider import CatalogProvider, ProviderStatus

ROOT = Path(__file__).resolve().parents[3]
OVERLAY = Path(__file__).resolve().parents[1] / "policies" / "catalog_metadata.yaml"


def _mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class LocalCatalogProvider(CatalogProvider):
    name = "local"

    def __init__(self, root: Path | None = None, overlay: Path | None = None) -> None:
        self.root = root or ROOT
        self.contracts_dir = self.root / "data_quality" / "contracts" / "definitions"
        self.products_dir = self.root / "data-platform" / "data-products"
        self.overlay_path = overlay or OVERLAY

    def status(self) -> ProviderStatus:
        ok = self.contracts_dir.exists() or self.products_dir.exists()
        return ProviderStatus(self.name, ok, "" if ok else "nenhum contrato encontrado no repositório",
                              writable=True)

    def _overlay(self) -> dict[str, dict[str, Any]]:
        if not self.overlay_path.exists():
            return {}
        return (yaml.safe_load(self.overlay_path.read_text(encoding="utf-8")) or {}).get("assets", {})

    def list_assets(self) -> list[Asset]:
        self.require_available()
        overlay = self._overlay()
        assets: dict[str, Asset] = {}
        for path in sorted(self.contracts_dir.glob("*.yaml")):
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            asset_id = f"silver.{raw['dataset']}"
            sla = raw.get("sla", {}) or {}
            assets[asset_id] = self._apply(Asset(
                asset_id=asset_id, name=raw["dataset"], asset_type=AssetType.TABLE,
                data_owner=raw.get("owner"), location=f"lakehouse/silver/{raw['dataset']}",
                columns=tuple((c, str(t)) for c, t in (raw.get("schema") or {}).items()),
                quality_sla={"min_rows": sla.get("min_rows"), "max_null_rate": sla.get("max_null_rate", {}),
                             "freshness_max_hours": sla.get("freshness_max_hours")},
                last_updated=_mtime(path), source="data_quality/contracts"), overlay.get(asset_id))
        for path in sorted(self.products_dir.glob("*/contract.yaml")):
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            asset_id = raw["name"]
            ports = raw.get("output_ports") or [{}]
            policy = raw.get("access_policy", {}) or {}
            assets[asset_id] = self._apply(Asset(
                asset_id=asset_id, name=asset_id, description=raw.get("description", ""),
                domain=raw.get("domain"), asset_type=AssetType.DATA_PRODUCT,
                data_owner=raw.get("owner"), location=ports[0].get("location"),
                columns=tuple((c["name"], c["type"]) for c in raw.get("schema", [])),
                upstream=tuple((raw.get("lineage") or {}).get("upstream", [])),
                quality_sla={"freshness": (raw.get("sla") or {}).get("freshness"),
                             "availability": (raw.get("sla") or {}).get("availability"),
                             "rules": raw.get("quality_rules", [])},
                classification=Classification.parse(policy.get("classification")),
                access_policy={"masking": policy.get("masking", [])},
                last_updated=_mtime(path), source="data-platform/data-products"), overlay.get(asset_id))
        for asset in list(assets.values()):
            for up in asset.upstream:
                if up not in assets:
                    assets[up] = Asset(asset_id=up, name=up, asset_type=AssetType.REFERENCE,
                                       description="Citado como upstream; sem contrato nem owner.",
                                       source="referenced-by-lineage")
        return self._with_consumers(list(assets.values()))

    @staticmethod
    def _apply(asset: Asset, extra: dict[str, Any] | None) -> Asset:
        if not extra:
            return asset
        changes: dict[str, Any] = {k: v for k, v in extra.items() if k in {
            "domain", "data_steward", "technical_owner", "retention_policy", "description"} and v}
        if extra.get("classification"):
            changes["classification"] = Classification.parse(extra["classification"])
        return asset.with_changes(**changes)

    @staticmethod
    def _with_consumers(assets: list[Asset]) -> list[Asset]:
        consumers: dict[str, list[str]] = {}
        for a in assets:
            for up in a.upstream:
                consumers.setdefault(up, []).append(a.asset_id)
        return [a.with_changes(consumers=tuple(sorted(consumers.get(a.asset_id, [])))) for a in assets]
