"""Advisor de layout Delta e configurações Spark a partir do perfil real dos dados.

Entrada: contagem de linhas, bytes e cardinalidade/skew por coluna (medidos ou informados).
Saída: recomendações com a regra que as disparou. Nada aqui é benchmark: são heurísticas
documentadas para serem CONFIRMADAS com Spark UI/EXPLAIN em volume representativo.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ColumnProfile:
    name: str
    distinct: int
    top_value_share: float = 0.0     # fração das linhas na chave mais frequente
    used_in_filters: bool = False
    used_in_joins: bool = False
    is_date: bool = False


def advise(rows: int, total_bytes: int, columns: list[ColumnProfile]) -> dict[str, object]:
    recs: list[dict[str, str]] = []
    gib = total_bytes / 2**30
    clustering = [c.name for c in columns if (c.used_in_filters or c.used_in_joins)
                  and c.distinct > 1000][:4]
    if gib < 1:
        recs.append({"rule": "small_table", "advice": "Não particionar nem clusterizar; OPTIMIZE "
                     "para compactar arquivos pequenos é suficiente."})
    else:
        partition = [c.name for c in columns if c.is_date and c.used_in_filters
                     and 10 <= c.distinct <= 5000]
        if partition and gib >= 1000:
            recs.append({"rule": "large_date_partition", "advice":
                         f"Partição por {partition[0]} só se cada partição ≥ 1 GiB; senão liquid "
                         "clustering."})
        if clustering:
            recs.append({"rule": "liquid_clustering", "advice":
                         f"CLUSTER BY ({', '.join(clustering)}) em vez de partição por chave de "
                         "alta cardinalidade (PI do Teradata NÃO vira PARTITIONED BY)."})
    for c in columns:
        if c.used_in_joins and c.top_value_share >= 0.2:
            recs.append({"rule": "skew", "advice":
                         f"{c.name} concentra {c.top_value_share:.0%} das linhas: habilitar "
                         "spark.sql.adaptive.skewJoin.enabled, avaliar salting ou tratar a chave "
                         "dominante separadamente."})
    shuffle = max(8, min(2000, int(total_bytes / (128 * 2**20)) or 8))
    recs.append({"rule": "aqe", "advice": f"AQE ligado; spark.sql.shuffle.partitions inicial ≈ "
                 f"{shuffle} (≈128 MiB/partição) — ajustar com Spark UI."})
    recs.append({"rule": "maintenance", "advice":
                 "OPTIMIZE + ANALYZE TABLE ... COMPUTE STATISTICS FOR COLUMNS <colunas de join/filtro> "
                 "após cargas grandes; VACUUM conforme retenção."})
    recs.append({"rule": "photon", "advice": "Photon: decisão de custo/performance — só adotar após "
                 "medir a mesma consulta com e sem Photon no seu volume."})
    return {"rows": rows, "bytes": total_bytes, "recommendations": recs,
            "disclaimer": "Heurística; confirmar com EXPLAIN e execução real."}
