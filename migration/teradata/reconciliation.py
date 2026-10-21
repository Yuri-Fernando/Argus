"""Reconciliação origem x destino independente do pipeline + gate de publicação da Gold.

O esperado é calculado só a partir dos arquivos de origem (manifesto conferido + contrato),
sem ler nenhuma tabela do destino; o destino é qualquer engine que exponha a Silver como
``{chave: linha canônica}`` e a Gold como ``{(region, status): (orders, revenue)}``.

Camadas da comparação (todas precisam passar):
1. contagem de chaves, ativos e tombstones;
2. presença de chaves (faltando / sobrando);
3. hash sha256 por chave + diff campo a campo das divergentes;
4. checksum de tabela independente de ordem;
5. Gold por (region, status) e KPIs comerciais;
6. operação: quarentena aberta <= limite do contrato e nenhum gap de CDC aberto.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from .contracts import Contract
from .model import canonical_hash, checksum_fragment, fold_state, load_batch

Rows = Mapping[str, Mapping[str, "str | None"]]
GoldRows = Mapping[tuple[str, str], tuple[int, str]]
SAMPLE_LIMIT = 20


def expected_state(manifests: list[Path], contract: Contract) -> dict[str, dict[str, str | None]]:
    batches = [load_batch(m, contract) for m in manifests]
    return {key: event.target_row(contract) for key, event in fold_state(batches).items()}


def row_hash(row: Mapping[str, str | None], contract: Contract) -> str:
    return canonical_hash(row[c] for c in contract.target_columns)


def table_profile(rows: Rows, contract: Contract) -> dict[str, Any]:
    checksum = 0
    active = deleted = 0
    revenue = Decimal("0")
    by_region: dict[str, Decimal] = {}
    for row in rows.values():
        checksum += checksum_fragment(row_hash(row, contract))
        if row["deleted"] == "true":
            deleted += 1
            continue
        active += 1
        amount = Decimal(row["amount"] or "0")
        revenue += amount
        region = str(row["region"])
        by_region[region] = by_region.get(region, Decimal("0")) + amount
    return {
        "keys": len(rows), "active": active, "deleted": deleted,
        "checksum": format(checksum % (1 << 64), "016x"),
        "kpis": {"active_orders": active, "total_revenue": f"{revenue:.2f}",
                 "revenue_by_region": {k: f"{v:.2f}" for k, v in sorted(by_region.items())}},
    }


def gold_from_rows(rows: Rows) -> dict[tuple[str, str], tuple[int, str]]:
    groups: dict[tuple[str, str], tuple[int, Decimal]] = {}
    for row in rows.values():
        if row["deleted"] == "true":
            continue
        group = (str(row["region"]), str(row["status"]))
        count, total = groups.get(group, (0, Decimal("0")))
        groups[group] = (count + 1, total + Decimal(row["amount"] or "0"))
    return {k: (n, f"{t:.2f}") for k, (n, t) in groups.items()}


def reconcile(contract: Contract, expected: Rows, actual: Rows, actual_gold: GoldRows,
              operational: Mapping[str, Any] | None = None) -> dict[str, Any]:
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    field_mismatches: list[dict[str, Any]] = []
    hash_mismatches = 0
    for key in sorted(set(expected) & set(actual)):
        if row_hash(expected[key], contract) == row_hash(actual[key], contract):
            continue
        hash_mismatches += 1
        diffs = {c: {"source": expected[key][c], "target": actual[key][c]}
                 for c in contract.target_columns if expected[key][c] != actual[key][c]}
        if len(field_mismatches) < SAMPLE_LIMIT:
            field_mismatches.append({"key": key, "columns": diffs})

    source, target = table_profile(expected, contract), table_profile(actual, contract)
    expected_gold = gold_from_rows(expected)
    gold_bad = sorted(
        g for g in set(expected_gold) | set(actual_gold)
        if expected_gold.get(g) != (None if g not in actual_gold else
                                    (int(actual_gold[g][0]), str(actual_gold[g][1]))))
    kpis_ok = source["kpis"] == target["kpis"]
    data_ok = (not missing and not extra and hash_mismatches == 0
               and source["checksum"] == target["checksum"]
               and (source["keys"], source["active"], source["deleted"])
               == (target["keys"], target["active"], target["deleted"]))

    operational = operational or {}
    open_quarantine = len(operational.get("open_quarantine", []))
    open_gaps = operational.get("open_gaps", [])
    max_quarantine = int(contract.extras.get("max_quarantine_rows", 0))
    reasons: list[str] = []
    if not data_ok:
        reasons.append("Silver diverge da origem (chaves/hash/checksum/contagens)")
    if gold_bad:
        reasons.append(f"Gold diverge em {len(gold_bad)} grupo(s)")
    if not kpis_ok:
        reasons.append("KPIs comerciais divergentes")
    if open_quarantine > max_quarantine:
        reasons.append(f"{open_quarantine} linha(s) em quarentena aberta (limite {max_quarantine})")
    if open_gaps:
        reasons.append(f"{len(open_gaps)} gap(s) de CDC aberto(s)")
    return {
        "passed": not reasons,
        "data_parity_passed": data_ok,
        "gate_reasons": reasons,
        "source": source,
        "target": target,
        "missing_keys": missing[:SAMPLE_LIMIT], "missing_count": len(missing),
        "extra_keys": extra[:SAMPLE_LIMIT], "extra_count": len(extra),
        "hash_mismatch_count": hash_mismatches,
        "field_mismatches": field_mismatches,
        "checksum_match": source["checksum"] == target["checksum"],
        "kpis_passed": kpis_ok,
        "gold": {
            "passed": not gold_bad,
            "mismatched_groups": [list(g) for g in gold_bad[:SAMPLE_LIMIT]],
            "expected": [{"region": r, "status": s, "orders": n, "revenue": v}
                         for (r, s), (n, v) in sorted(expected_gold.items())],
            "actual": [{"region": r, "status": s, "orders": int(n), "revenue": str(v)}
                       for (r, s), (n, v) in sorted(actual_gold.items())],
        },
        "operational": {"open_quarantine": open_quarantine, "max_quarantine_rows": max_quarantine,
                        "open_gaps": open_gaps},
    }
