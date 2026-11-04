"""Grafo consultável de dependências + análise de impacto.

Indexador sobre o que já existe, sem substituir a persistência original:
- eventos OpenLineage de ``lakehouse/lineage/emitter.py`` (SQLite ``lineage_events`` ou JSONL) ->
  arestas **OBSERVED** (dataset de entrada -> dataset de saída, com o job e o run que as
  evidenciam);
- ``upstream`` dos contratos/catálogo -> arestas **DECLARED**;
- colunas de mesmo nome entre ativo a montante e a jusante -> correspondência **inferida** usada só na
  análise de impacto (nível ``likely``); heurística, nunca tratada como fato. Hoje não é materializada
  como aresta (``Provenance.INFERRED`` está reservado para fontes futuras);
- ``upstream`` que não existe no catálogo nem em eventos -> aresta **UNKNOWN**.

Não existe aqui linhagem automática ponta a ponta entre Databricks e Snowflake: só o que foi
observado nos eventos locais ou declarado nos contratos.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from ..domain import Asset, AssetType, Provenance

_RANK = {Provenance.OBSERVED: 3, Provenance.DECLARED: 2, Provenance.INFERRED: 1, Provenance.UNKNOWN: 0}


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    provenance: Provenance
    jobs: tuple[str, ...] = ()
    run_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"src": self.src, "dst": self.dst, "provenance": self.provenance.value,
                "jobs": list(self.jobs), "run_ids": list(self.run_ids)}


@dataclass
class ImpactItem:
    asset_id: str
    depth: int
    path: list[str]
    weakest_provenance: str
    column_match: bool
    level: str                      # likely | possible
    jobs: list[str] = field(default_factory=list)
    asset_type: str = "table"

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def load_events_sqlite(path: str | Path) -> list[dict[str, Any]]:
    conn = sqlite3.connect(str(path))
    try:
        return [json.loads(r[0]) for r in conn.execute(
            "SELECT payload_json FROM lineage_events ORDER BY id")]
    finally:
        conn.close()


def load_events_jsonl(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


class LineageGraph:
    def __init__(self) -> None:
        self.edges: dict[tuple[str, str], Edge] = {}
        self.assets: dict[str, Asset] = {}
        self.observed_datasets: set[str] = set()
        self.job_outputs: dict[str, set[str]] = defaultdict(set)
        self.job_inputs: dict[str, set[str]] = defaultdict(set)
        self.failed_jobs: dict[str, str] = {}
        self.consumers_ai: dict[str, list[str]] = defaultdict(list)

    # ---- construção -------------------------------------------------------------------------------
    def _add(self, edge: Edge) -> None:
        key = (edge.src, edge.dst)
        old = self.edges.get(key)
        if old is None or _RANK[edge.provenance] > _RANK[old.provenance]:
            self.edges[key] = Edge(edge.src, edge.dst, edge.provenance,
                                   tuple(sorted(set(edge.jobs) | set(old.jobs if old else ()))),
                                   tuple(sorted(set(edge.run_ids) | set(old.run_ids if old else ()))))
        elif old is not None:
            self.edges[key] = Edge(old.src, old.dst, old.provenance,
                                   tuple(sorted(set(old.jobs) | set(edge.jobs))),
                                   tuple(sorted(set(old.run_ids) | set(edge.run_ids))))

    def add_openlineage_events(self, events: Iterable[dict[str, Any]]) -> "LineageGraph":
        for ev in events:
            job = ev["job"]["name"]
            run_id = ev["run"]["runId"]
            if ev["eventType"] == "FAIL":
                self.failed_jobs[job] = run_id
            if ev["eventType"] != "COMPLETE":
                continue
            ins = [d["name"] for d in ev.get("inputs", [])]
            outs = [d["name"] for d in ev.get("outputs", [])]
            self.observed_datasets.update(ins + outs)
            self.job_inputs[job].update(ins)
            self.job_outputs[job].update(outs)
            for src in ins:
                for dst in outs:
                    self._add(Edge(src, dst, Provenance.OBSERVED, (job,), (run_id,)))
        return self

    def add_assets(self, assets: Iterable[Asset]) -> "LineageGraph":
        for a in assets:
            self.assets[a.asset_id] = a
        for a in list(self.assets.values()):
            for up in a.upstream:
                known = up in self.assets and self.assets[up].asset_type is not AssetType.REFERENCE
                known = known or up in self.observed_datasets
                self._add(Edge(up, a.asset_id, Provenance.DECLARED if known else Provenance.UNKNOWN))
        return self

    def add_ai_consumers(self, mapping: dict[str, list[str]]) -> "LineageGraph":
        for asset_id, systems in mapping.items():
            self.consumers_ai[asset_id].extend(s for s in systems if s not in self.consumers_ai[asset_id])
        return self

    # ---- consultas ---------------------------------------------------------------------------------
    def _adj(self, reverse: bool = False) -> dict[str, list[Edge]]:
        adj: dict[str, list[Edge]] = defaultdict(list)
        for e in self.edges.values():
            adj[e.dst if reverse else e.src].append(e)
        return adj

    def downstream(self, asset_id: str) -> list[str]:
        return [i.asset_id for i in self._walk(asset_id, reverse=False)]

    def upstream(self, asset_id: str) -> list[str]:
        return [i.asset_id for i in self._walk(asset_id, reverse=True)]

    def _walk(self, start: str, *, reverse: bool, column: str | None = None) -> list[ImpactItem]:
        adj = self._adj(reverse)
        seen: dict[str, ImpactItem] = {}
        queue: deque[tuple[str, list[str], Provenance, list[str]]] = deque(
            [(start, [start], Provenance.OBSERVED, [])])
        while queue:
            node, path, weakest, jobs = queue.popleft()
            for edge in adj.get(node, []):
                nxt = edge.src if reverse else edge.dst
                if nxt in seen or nxt == start:
                    continue
                w = edge.provenance if _RANK[edge.provenance] < _RANK[weakest] else weakest
                j = sorted(set(jobs) | set(edge.jobs))
                asset = self.assets.get(nxt)
                match = bool(column and asset and column in asset.column_names)
                item = ImpactItem(nxt, len(path), path + [nxt], w.value, match,
                                  "likely" if match else "possible", j,
                                  asset.asset_type.value if asset else "unregistered")
                seen[nxt] = item
                queue.append((nxt, path + [nxt], w, j))
        return list(seen.values())

    def impact_of_column_change(self, asset_id: str, column: str) -> dict[str, Any]:
        """Quem pode ser afetado por mudar ``column`` em ``asset_id``.

        ``likely``: o consumidor a jusante declara uma coluna de mesmo nome (INFERRED);
        ``possible``: dependência de tabela sem evidência de uso da coluna.
        Ativos sem o schema da coluna conhecido nunca são tratados como seguros.
        """
        source = self.assets.get(asset_id)
        column_exists = bool(source and column in source.column_names)
        items = self._walk(asset_id, reverse=False, column=column)
        items.sort(key=lambda i: (i.level != "likely", i.depth, i.asset_id))
        products = [i.asset_id for i in items if i.asset_type == "data_product"]
        jobs = sorted({j for i in items for j in i.jobs}
                      | {j for j, ins in self.job_inputs.items() if asset_id in ins}
                      | {j for j, outs in self.job_outputs.items() if asset_id in outs})
        ai = sorted({s for i in items for s in self.consumers_ai.get(i.asset_id, [])}
                    | set(self.consumers_ai.get(asset_id, [])))
        return {
            "asset": asset_id, "column": column, "column_known_in_source": column_exists,
            "impacted": [i.to_dict() for i in items],
            "data_products": products, "processes": jobs, "ai_systems": ai,
            "note": ("Coluna não consta no schema catalogado do ativo de origem; impacto calculado por "
                     "dependência de tabela." if not column_exists else
                     "likely = coluna de mesmo nome no consumidor (inferido); possible = só dependência de tabela."),
        }

    def propagate_alert(self, asset_id: str) -> dict[str, Any]:
        """Consumidores a notificar quando ``asset_id`` falha na qualidade."""
        items = self._walk(asset_id, reverse=False)
        owners = {}
        for i in items:
            a = self.assets.get(i.asset_id)
            owners[i.asset_id] = {"data_owner": a.data_owner if a else None,
                                  "data_steward": a.data_steward if a else None}
        return {"asset": asset_id, "downstream": [i.to_dict() for i in items], "notify": owners,
                "ai_systems": sorted({s for i in items for s in self.consumers_ai.get(i.asset_id, [])}
                                     | set(self.consumers_ai.get(asset_id, [])))}

    def coverage(self) -> dict[str, Any]:
        catalogued = [a for a in self.assets.values() if a.asset_type is not AssetType.REFERENCE]
        touching = {n for e in self.edges.values() for n in (e.src, e.dst)}
        observed = {n for e in self.edges.values() if e.provenance is Provenance.OBSERVED for n in (e.src, e.dst)}
        total = len(catalogued)
        return {"catalogued_assets": total,
                "with_any_lineage": sum(1 for a in catalogued if a.asset_id in touching),
                "with_observed_lineage": sum(1 for a in catalogued if a.asset_id in observed),
                "edges": {p.value: sum(1 for e in self.edges.values() if e.provenance is p) for p in Provenance}}

    def to_mermaid(self) -> str:
        style = {Provenance.OBSERVED: "-->", Provenance.DECLARED: "-.->", Provenance.INFERRED: "-.->",
                 Provenance.UNKNOWN: "-.-x"}
        safe = lambda s: s.replace(".", "_").replace("-", "_")  # noqa: E731
        lines = ["flowchart LR"]
        for e in sorted(self.edges.values(), key=lambda x: (x.src, x.dst)):
            lines.append(f'  {safe(e.src)}["{e.src}"] {style[e.provenance]}|{e.provenance.value}| '
                         f'{safe(e.dst)}["{e.dst}"]')
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"edges": [e.to_dict() for e in sorted(self.edges.values(), key=lambda x: (x.src, x.dst))],
                "coverage": self.coverage()}
