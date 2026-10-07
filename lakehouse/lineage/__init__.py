"""Minimal OpenLineage-compatible lineage emission for the Lakehouse.

Closes the "OpenLineage" gap from
`Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt` §3: real
lineage events (not a diagram, not a doc) for every Bronze->Silver(->DQ)
step, persisted locally.

Honest limitation, documented rather than hidden: this does NOT use the
official `openlineage-python` client or ship an HTTP transport to a real
Marquez/DataHub backend -- that would require a running lineage backend,
which breaks this project's local-first, zero-external-dependency default
(see `lakehouse/bronze/common.py`'s docstring on the same principle for the
pandas-vs-Spark engine choice). What IS real: `LineageEmitter` builds
event payloads that follow the OpenLineage spec's documented shape
(`eventType`, `eventTime`, `producer`, `job{namespace,name}`,
`run{runId,facets}`, `inputs[]`, `outputs[]` with `schema`/`rowCount`-style
facets) -- see https://openlineage.io/docs/spec/object-model -- so the
events this module writes could be forwarded to a real OpenLineage HTTP
backend by swapping `LineageEmitter._persist()` for an HTTP POST, without
changing a single call site in `lakehouse/run_pipeline.py`.
"""
from __future__ import annotations

from lakehouse.lineage.emitter import Dataset, LineageEmitter, get_default_emitter

__all__ = ["Dataset", "LineageEmitter", "get_default_emitter"]
