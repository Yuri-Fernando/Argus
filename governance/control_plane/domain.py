"""Entidades e regras de domínio do control plane (sem I/O)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from enum import Enum
from typing import Any


class Classification(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"

    @property
    def level(self) -> int:
        return ("public", "internal", "confidential", "restricted").index(self.value)

    @classmethod
    def parse(cls, value: str | None) -> "Classification | None":
        if value is None or value == "":
            return None
        try:
            return cls(str(value).lower())
        except ValueError as exc:
            raise ValueError(f"classificação inválida: {value!r}") from exc


class AssetType(str, Enum):
    TABLE = "table"
    DATA_PRODUCT = "data_product"
    REFERENCE = "reference"      # citado por lineage/contrato, ainda não catalogado


class GovernanceState(str, Enum):
    GOVERNED = "GOVERNED"        # owner + steward + classificação definidos
    PENDING = "PENDING"          # tem owner, falta steward e/ou classificação
    UNOWNED = "UNOWNED"          # sem owner: nunca é considerado governado


class Provenance(str, Enum):
    OBSERVED = "observed"        # evento OpenLineage real
    DECLARED = "declared"        # declarado em contrato/YAML
    INFERRED = "inferred"        # heurística (ex.: mesmo nome de coluna)
    UNKNOWN = "unknown"          # referência sem evidência de existência


@dataclass(frozen=True)
class Asset:
    asset_id: str
    name: str
    description: str = ""
    domain: str | None = None
    asset_type: AssetType = AssetType.TABLE
    data_owner: str | None = None
    data_steward: str | None = None
    technical_owner: str | None = None
    classification: Classification | None = None
    location: str | None = None
    columns: tuple[tuple[str, str], ...] = ()
    upstream: tuple[str, ...] = ()
    consumers: tuple[str, ...] = ()
    quality_sla: dict[str, Any] = field(default_factory=dict)
    retention_policy: str | None = None
    access_policy: dict[str, Any] = field(default_factory=dict)
    last_updated: str | None = None
    source: str = "local"

    def missing_governance(self) -> list[str]:
        gaps = []
        if not self.data_owner:
            gaps.append("data_owner")
        if not self.data_steward:
            gaps.append("data_steward")
        if self.classification is None:
            gaps.append("classification")
        return gaps

    @property
    def state(self) -> GovernanceState:
        if not self.data_owner:
            return GovernanceState.UNOWNED
        return GovernanceState.PENDING if self.missing_governance() else GovernanceState.GOVERNED

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(c for c, _ in self.columns)

    def with_changes(self, **changes: Any) -> "Asset":
        return replace(self, **changes)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["asset_type"] = self.asset_type.value
        data["classification"] = self.classification.value if self.classification else None
        data["columns"] = [list(c) for c in self.columns]
        data["state"] = self.state.value
        data["missing_governance"] = self.missing_governance()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Asset":
        return cls(
            asset_id=data["asset_id"], name=data.get("name") or data["asset_id"],
            description=data.get("description", ""), domain=data.get("domain"),
            asset_type=AssetType(data.get("asset_type", "table")),
            data_owner=data.get("data_owner"), data_steward=data.get("data_steward"),
            technical_owner=data.get("technical_owner"),
            classification=Classification.parse(data.get("classification")),
            location=data.get("location"),
            columns=tuple((c[0], c[1]) for c in data.get("columns", [])),
            upstream=tuple(data.get("upstream", [])), consumers=tuple(data.get("consumers", [])),
            quality_sla=dict(data.get("quality_sla", {})), retention_policy=data.get("retention_policy"),
            access_policy=dict(data.get("access_policy", {})), last_updated=data.get("last_updated"),
            source=data.get("source", "local"),
        )


@dataclass(frozen=True)
class Issue:
    code: str
    message: str
    severity: str = "warning"   # warning | error
    asset_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Principal:
    """Identidade já autenticada (resolvida no servidor)."""
    principal_id: str
    kind: str                     # human | agent
    roles: tuple[str, ...]
    teams: tuple[str, ...] = ()
    on_behalf_of: str | None = None   # agentes: usuário humano cujo contexto herdam


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    action: str
    resource: str
    principal_id: str
    via: str = "deny_by_default"   # role:<r> | grant:<id> | deny_by_default | ...

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
