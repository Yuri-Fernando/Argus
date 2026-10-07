"""Schema evolution registry for the Lakehouse (Bronze->Silver boundary).

Closes the "schema evolution" gap from
`Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt` §3: a source
column being added, removed, or changing type must not silently corrupt
data or crash the pipeline — it must be detected, versioned, and logged.

See `registry.py` for the SQLite-backed implementation and
`lakehouse/silver/common.py::enforce_schema` for the integration point.
"""
from __future__ import annotations

from lakehouse.schema_registry.registry import SchemaDiff, SchemaRegistry, get_default_registry

__all__ = ["SchemaDiff", "SchemaRegistry", "get_default_registry"]
