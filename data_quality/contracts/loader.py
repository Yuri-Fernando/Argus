"""Loads declarative YAML contracts from `data_quality/contracts/definitions/`."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFINITIONS_DIR = Path(__file__).resolve().parent / "definitions"


@dataclass
class DataContract:
    dataset: str
    owner: str
    version: int
    schema: dict[str, str]                 # {column: expected pandas-dtype family}
    min_rows: int = 0
    max_null_rate: dict[str, float] = field(default_factory=dict)  # {column: max allowed null fraction}
    freshness_column: str | None = None
    freshness_max_hours: float | None = None

    @classmethod
    def from_dict(cls, raw: dict) -> "DataContract":
        sla = raw.get("sla", {}) or {}
        return cls(
            dataset=raw["dataset"],
            owner=raw["owner"],
            version=int(raw.get("version", 1)),
            schema=dict(raw["schema"]),
            min_rows=int(sla.get("min_rows", 0)),
            max_null_rate=dict(sla.get("max_null_rate", {}) or {}),
            freshness_column=sla.get("freshness_column"),
            freshness_max_hours=sla.get("freshness_max_hours"),
        )


def load_contract(dataset: str, definitions_dir: Path = DEFINITIONS_DIR) -> DataContract:
    path = definitions_dir / f"{dataset}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"No data contract defined for dataset '{dataset}' (expected {path})")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return DataContract.from_dict(raw)


def load_all_contracts(definitions_dir: Path = DEFINITIONS_DIR) -> dict[str, DataContract]:
    contracts = {}
    if not definitions_dir.exists():
        return contracts
    for path in sorted(definitions_dir.glob("*.yaml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        contract = DataContract.from_dict(raw)
        contracts[contract.dataset] = contract
    return contracts
