"""Contrato dos provedores de catálogo.

Regra central: **ausência de conexão não é catálogo vazio válido**. Um provedor indisponível
levanta ``ProviderUnavailable`` (com o motivo); nunca devolve ``[]`` fingindo sucesso.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from ..domain import Asset


class ProviderUnavailable(RuntimeError):
    def __init__(self, provider: str, reason: str) -> None:
        super().__init__(f"{provider} indisponível: {reason}")
        self.provider, self.reason = provider, reason


@dataclass(frozen=True)
class ProviderStatus:
    name: str
    available: bool
    reason: str = ""
    writable: bool = False


class CatalogProvider(ABC):
    name: str = "provider"

    @abstractmethod
    def status(self) -> ProviderStatus: ...

    @abstractmethod
    def list_assets(self) -> list[Asset]:
        """Lista os ativos. Levanta ProviderUnavailable se não puder consultar."""

    def require_available(self) -> None:
        st = self.status()
        if not st.available:
            raise ProviderUnavailable(st.name, st.reason)
