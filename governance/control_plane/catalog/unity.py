"""UnityCatalogProvider: metadados reais via SDK oficial (``databricks-sdk``), somente leitura.

STATUS: CODIFICADO, NÃO EXECUTADO contra um workspace (não há workspace/credencial nesta base).
O mapeamento e a paginação são testados com um cliente falso injetado (``tests/governance``).

Propriedades:
- desabilitado sem configuração válida (``DATABRICKS_HOST`` + credencial, e o SDK instalado);
- usa a identidade autenticada do chamador: só enxerga o que o Unity Catalog permite a ela, e não
  solicita privilégio de administrador (apenas ``catalogs/schemas/tables.list``);
- paginação completa: os iteradores do SDK são consumidos até o fim (cada página é buscada sob
  demanda); nenhum ``limit`` silencioso;
- schema/tabela que a identidade não pode listar vira *aviso* (``last_warnings``), não ativo ausente
  silencioso; falha ao listar catálogos levanta ``ProviderUnavailable``.

O Unity Catalog guarda ``owner`` técnico, comentário e colunas; steward/classificação do Argus só
aparecem se existirem como *table properties* (``data_owner``, ``data_steward``, ``classification``).
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Mapping

from ..domain import Asset, AssetType, Classification
from .provider import CatalogProvider, ProviderStatus, ProviderUnavailable


class UnityCatalogProvider(CatalogProvider):
    name = "unity_catalog"

    def __init__(self, catalog: str | None = None, client: Any = None,
                 env: Mapping[str, str] | None = None) -> None:
        self.catalog = catalog
        self._client = client
        self._env = env if env is not None else os.environ
        self.last_warnings: list[str] = []

    def status(self) -> ProviderStatus:
        if self._client is not None:
            return ProviderStatus(self.name, True)
        if not self._env.get("DATABRICKS_HOST"):
            return ProviderStatus(self.name, False, "DATABRICKS_HOST não configurado")
        has_cred = bool(self._env.get("DATABRICKS_TOKEN")
                        or (self._env.get("DATABRICKS_CLIENT_ID") and self._env.get("DATABRICKS_CLIENT_SECRET")))
        if not has_cred:
            return ProviderStatus(self.name, False, "credencial Databricks (token ou OAuth M2M) ausente")
        try:
            import databricks.sdk  # noqa: F401
        except ImportError:
            return ProviderStatus(self.name, False, "pacote databricks-sdk não instalado")
        return ProviderStatus(self.name, True)

    def _get_client(self) -> Any:
        self.require_available()
        if self._client is None:
            from databricks.sdk import WorkspaceClient
            self._client = WorkspaceClient()   # credenciais do ambiente; nada embutido no código
        return self._client

    def list_assets(self) -> list[Asset]:
        client = self._get_client()
        self.last_warnings = []
        assets: list[Asset] = []
        try:
            catalogs = [c.name for c in client.catalogs.list()]
        except Exception as exc:  # noqa: BLE001 - qualquer falha do SDK vira indisponibilidade explícita
            raise ProviderUnavailable(self.name, f"falha ao listar catálogos: {type(exc).__name__}: {exc}") from exc
        for catalog in catalogs:
            if self.catalog and catalog != self.catalog:
                continue
            try:
                schemas = [s.name for s in client.schemas.list(catalog_name=catalog)]
            except Exception as exc:  # noqa: BLE001
                self.last_warnings.append(f"{catalog}: schemas não listados ({type(exc).__name__})")
                continue
            for schema in schemas:
                if schema == "information_schema":
                    continue
                try:
                    for table in client.tables.list(catalog_name=catalog, schema_name=schema):
                        assets.append(self._map(table))
                except Exception as exc:  # noqa: BLE001
                    self.last_warnings.append(f"{catalog}.{schema}: tabelas não listadas ({type(exc).__name__})")
        return assets

    @staticmethod
    def _map(table: Any) -> Asset:
        props = dict(getattr(table, "properties", None) or {})
        updated = getattr(table, "updated_at", None)
        return Asset(
            asset_id=table.full_name, name=table.name, description=getattr(table, "comment", None) or "",
            asset_type=AssetType.TABLE, technical_owner=getattr(table, "owner", None),
            data_owner=props.get("data_owner"), data_steward=props.get("data_steward"),
            classification=Classification.parse(props.get("classification")),
            location=table.full_name,
            columns=tuple((c.name, getattr(c, "type_text", "") or "") for c in (table.columns or [])),
            retention_policy=props.get("retention_policy"),
            last_updated=(datetime.fromtimestamp(updated / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                          if updated else None),
            source="unity_catalog")
