"""Engines de execução: ``sqlite`` (referência offline) e ``delta`` (PySpark + Delta Lake)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..contracts import Contract


def create_engine(kind: str, workdir: Path, contract: Contract, **options: Any) -> Any:
    if kind == "sqlite":
        from .sqlite_engine import SqliteEngine
        return SqliteEngine(workdir, contract)
    if kind == "delta":
        from .spark_engine import SparkEngine
        return SparkEngine(workdir, contract, **options)
    raise ValueError(f"engine desconhecido: {kind}")
