"""OpenMetadataProvider (opcional): importa metadados via REST oficial, somente leitura.

STATUS: CODIFICADO, NÃO EXECUTADO contra um servidor OpenMetadata (não há instância nesta base);
testado com um transporte HTTP falso injetado. Nunca é dependência da execução local: sem
``OPENMETADATA_HOST`` fica desabilitado. Usa apenas ``urllib`` da biblioteca padrão.

Paginação: ``GET /api/v1/tables?limit=N&after=<cursor>`` até o cursor ``paging.after`` acabar.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping

from ..domain import Asset, AssetType, Classification
from .provider import CatalogProvider, ProviderStatus, ProviderUnavailable

HttpGet = Callable[[str, dict[str, str]], dict[str, Any]]


def _urllib_get(url: str, headers: dict[str, str]) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - host vem de configuração do operador
        return json.loads(resp.read().decode("utf-8"))


class OpenMetadataProvider(CatalogProvider):
    name = "openmetadata"

    def __init__(self, http_get: HttpGet | None = None, env: Mapping[str, str] | None = None,
                 page_size: int = 100) -> None:
        self._http = http_get or _urllib_get
        self._env = env if env is not None else os.environ
        self.page_size = page_size

    def status(self) -> ProviderStatus:
        if not self._env.get("OPENMETADATA_HOST"):
            return ProviderStatus(self.name, False, "OPENMETADATA_HOST não configurado (integração opcional)")
        return ProviderStatus(self.name, True)

    def list_assets(self) -> list[Asset]:
        self.require_available()
        host = self._env["OPENMETADATA_HOST"].rstrip("/")
        headers = {"Accept": "application/json"}
        if self._env.get("OPENMETADATA_TOKEN"):
            headers["Authorization"] = f"Bearer {self._env['OPENMETADATA_TOKEN']}"
        assets: list[Asset] = []
        after: str | None = None
        while True:
            query = {"limit": str(self.page_size), "fields": "columns,owners,tags,domain"}
            if after:
                query["after"] = after
            try:
                page = self._http(f"{host}/api/v1/tables?{urllib.parse.urlencode(query)}", headers)
            except Exception as exc:  # noqa: BLE001
                raise ProviderUnavailable(self.name, f"falha HTTP: {type(exc).__name__}: {exc}") from exc
            assets.extend(self._map(t) for t in page.get("data", []))
            after = (page.get("paging") or {}).get("after")
            if not after:
                return assets

    @staticmethod
    def _map(table: dict[str, Any]) -> Asset:
        owners = table.get("owners") or []
        classification = None
        for tag in table.get("tags") or []:
            fqn = str(tag.get("tagFQN", ""))
            if fqn.lower().startswith("classification."):
                classification = Classification.parse(fqn.split(".", 1)[1])
        fqn = table["fullyQualifiedName"]
        return Asset(
            asset_id=fqn, name=table.get("name", fqn), description=table.get("description") or "",
            domain=(table.get("domain") or {}).get("name"), asset_type=AssetType.TABLE,
            data_owner=owners[0].get("name") if owners else None, classification=classification,
            location=fqn, columns=tuple((c["name"], str(c.get("dataType", ""))) for c in table.get("columns", [])),
            source="openmetadata")
