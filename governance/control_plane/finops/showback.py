"""FinOps e showback analítico (adaptador sintético + contrato para billing real).

Separação obrigatória dos tipos de custo (nunca somados como "gasto real"):
- ``observed``  : valor informado por uma fonte de billing (aqui: fixture sintética rotulada);
- ``estimated`` : DBU-horas x tabela de preços (premissa); **não** é gasto real;
- ``shared``    : custo de plataforma a ratear entre domínios;
- ``unallocated``: custo sem domínio responsável (e rateio sem base).

Reconciliação por tipo e total: ``custo total = alocado + não alocado``, em ``Decimal``, com o
resto de arredondamento absorvido pelo maior domínio para fechar exatamente.
Oportunidades de otimização são sinais para investigação, sem valor de economia inventado.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any, Protocol

import yaml

POLICY = Path(__file__).resolve().parents[1] / "policies" / "finops.yaml"
CENT = Decimal("0.0001")
KINDS = ("observed", "estimated")


@dataclass(frozen=True)
class UsageRecord:
    workload_id: str
    job: str
    domain: str | None
    data_product: str | None
    environment: str
    project: str
    day: str
    dbu_hours: Decimal
    cost_usd: Decimal
    cost_kind: str          # observed | estimated | shared
    source: str


class BillingSource(Protocol):
    """Contrato para fontes reais de billing (ex.: Databricks system.billing.usage)."""

    name: str

    def usage(self, month: str) -> list[UsageRecord]: ...


def load_policy(path: Path | str | None = None) -> dict[str, Any]:
    return yaml.safe_load(Path(path or POLICY).read_text(encoding="utf-8"))


def _q(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_EVEN)


class SyntheticBillingSource:
    """Gera uso determinístico a partir de ``policies/finops.yaml`` (sem aleatoriedade)."""

    name = "synthetic-billing-fixture"

    def __init__(self, policy: dict[str, Any] | None = None) -> None:
        self.policy = policy or load_policy()

    def usage(self, month: str) -> list[UsageRecord]:
        rates = self.policy["rate_card_usd_per_dbu_hour"]
        records: list[UsageRecord] = []
        for w in self.policy["workloads"]:
            runs, per_run = int(w["runs_per_month"]), Decimal(str(w["dbu_hours_per_run"]))
            days = min(runs, 30)
            base, extra = divmod(runs, days)
            for d in range(days):
                n = base + (1 if d < extra else 0)
                jitter = Decimal((int(hashlib.sha256(f"{w['id']}{month}{d}".encode()).hexdigest(), 16) % 21) - 10) / 100
                dbu = _q(per_run * n * (Decimal(1) + jitter))
                cost = _q(dbu * Decimal(str(rates[w["env"]])))
                records.append(UsageRecord(
                    w["id"], w["job"], w.get("domain"), w.get("data_product"), w["env"], w["project"],
                    f"{month}-{d + 1:02d}", dbu, cost, w["cost_kind"], self.name))
        return records


def _allocate_shared(shared_total: Decimal, base: dict[str, Decimal]) -> tuple[dict[str, Decimal], Decimal]:
    """Rateio proporcional; resto de arredondamento vai ao maior domínio. Sem base => tudo não alocado."""
    total_base = sum(base.values(), Decimal(0))
    if shared_total == 0:
        return {}, Decimal(0)
    if total_base == 0:
        return {}, shared_total
    shares = {d: _q(shared_total * v / total_base) for d, v in base.items()}
    residue = shared_total - sum(shares.values(), Decimal(0))
    biggest = max(base, key=lambda d: (base[d], d))
    shares[biggest] += residue
    return shares, Decimal(0)


class ShowbackReport:
    def __init__(self, source: BillingSource, policy: dict[str, Any] | None = None) -> None:
        self.source, self.policy = source, policy or load_policy()

    def monthly(self, month: str) -> dict[str, Any]:
        records = self.source.usage(month)
        total_by_kind: dict[str, Decimal] = defaultdict(Decimal)
        direct: dict[str, dict[str, Decimal]] = {k: defaultdict(Decimal) for k in KINDS}
        shared_total = Decimal(0)
        unalloc: dict[str, Decimal] = defaultdict(Decimal)
        per_workload: dict[str, dict[str, Any]] = {}
        per_product: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        per_env: dict[str, Decimal] = defaultdict(Decimal)
        for r in records:
            total_by_kind[r.cost_kind] += r.cost_usd
            per_env[r.environment] += r.cost_usd
            w = per_workload.setdefault(r.workload_id, {
                "workload": r.workload_id, "job": r.job, "domain": r.domain, "data_product": r.data_product,
                "environment": r.environment, "cost_kind": r.cost_kind, "dbu_hours": Decimal(0),
                "cost_usd": Decimal(0)})
            w["dbu_hours"] += r.dbu_hours
            w["cost_usd"] += r.cost_usd
            if r.cost_kind == "shared":
                shared_total += r.cost_usd
            elif r.domain:
                direct[r.cost_kind][r.domain] += r.cost_usd
                if r.data_product:
                    per_product[r.data_product][r.cost_kind] += r.cost_usd
            else:
                unalloc[r.cost_kind] += r.cost_usd

        domains = sorted({d for k in KINDS for d in direct[k]})
        # rateio do compartilhado, separado por tipo de custo de base (observed/estimated)
        base_all = {d: sum((direct[k].get(d, Decimal(0)) for k in KINDS), Decimal(0)) for d in domains}
        shares, shared_unalloc = _allocate_shared(shared_total, base_all)
        by_domain = {}
        for d in domains:
            by_domain[d] = {
                "observed": _q(direct["observed"].get(d, Decimal(0))),
                "estimated": _q(direct["estimated"].get(d, Decimal(0))),
                "shared_allocated": _q(shares.get(d, Decimal(0)))}
            by_domain[d]["total"] = (by_domain[d]["observed"] + by_domain[d]["estimated"]
                                     + by_domain[d]["shared_allocated"])
        unallocated = {"observed": _q(unalloc.get("observed", Decimal(0))),
                       "estimated": _q(unalloc.get("estimated", Decimal(0))),
                       "shared_without_base": _q(shared_unalloc)}
        unallocated["total"] = sum(unallocated.values(), Decimal(0))
        allocated_total = sum((v["total"] for v in by_domain.values()), Decimal(0))
        grand = _q(sum(total_by_kind.values(), Decimal(0)))
        reconciled = (allocated_total + unallocated["total"]) == grand
        budgets = self.policy["budgets_usd_per_month"]
        th = self.policy["budget_alert_thresholds"]
        alerts = []
        for d, v in by_domain.items():
            b = Decimal(str(budgets.get(d))) if budgets.get(d) is not None else None
            if b:
                ratio = v["total"] / b
                level = "BREACH" if ratio >= Decimal(str(th["breach"])) else (
                    "WARN" if ratio >= Decimal(str(th["warn"])) else None)
                if level:
                    alerts.append({"domain": d, "level": level, "spent_usd": str(v["total"]),
                                   "budget_usd": str(b), "ratio": str(_q(ratio)),
                                   "note": "inclui custo estimado e rateio; não é fatura real"})
        workloads = sorted(per_workload.values(), key=lambda w: (-w["cost_usd"], w["workload"]))
        return {
            "month": month, "currency": self.policy["currency"], "source": self.source.name,
            "disclaimer": ("Valores SINTÉTICOS: 'observed' vem de fixture rotulada, 'estimated' = DBU-horas x "
                           "tabela de preços (premissa). Nada aqui é gasto real."),
            "totals_by_kind": {k: str(_q(total_by_kind.get(k, Decimal(0)))) for k in ("observed", "estimated", "shared")},
            "total_usd": str(grand),
            "by_domain": {d: {k: str(x) for k, x in v.items()} for d, v in by_domain.items()},
            "unallocated": {k: str(v) for k, v in unallocated.items()},
            "by_data_product": {p: {k: str(_q(x)) for k, x in v.items()} for p, v in sorted(per_product.items())},
            "by_environment": {e: str(_q(v)) for e, v in sorted(per_env.items())},
            "top_workloads": [{**w, "dbu_hours": str(_q(w["dbu_hours"])), "cost_usd": str(_q(w["cost_usd"]))}
                              for w in workloads[:5]],
            "budget_alerts": alerts,
            "optimization_opportunities": self._opportunities(workloads, by_domain, unallocated),
            "reconciliation": {"total": str(grand), "allocated": str(allocated_total),
                               "unallocated": str(unallocated["total"]), "balanced": reconciled},
        }

    def _opportunities(self, workloads: list[dict[str, Any]], by_domain: dict[str, dict[str, Decimal]],
                       unallocated: dict[str, Decimal]) -> list[dict[str, str]]:
        ops: list[dict[str, str]] = []
        fresh = self.policy.get("product_freshness_minutes", {})
        runs = {w["id"]: int(w["runs_per_month"]) for w in self.policy["workloads"]}
        for w in workloads:
            domain = w["domain"]
            if domain and domain in by_domain and by_domain[domain]["total"] > 0:
                share = w["cost_usd"] / by_domain[domain]["total"]
                if share >= Decimal("0.5"):
                    ops.append({"workload": w["workload"], "signal": "dominant_cost_driver",
                                "detail": f"{share:.0%} do custo do domínio {domain}; investigar partições/clusters"})
            product, minutes = w["data_product"], fresh.get(w["data_product"])
            if product and minutes:
                needed = max(1, round(30 * 24 * 60 / minutes))
                if runs[w["workload"]] > 2 * needed:
                    ops.append({"workload": w["workload"], "signal": "run_frequency_vs_freshness",
                                "detail": (f"{runs[w['workload']]} execuções/mês para frescor de {minutes} min "
                                           f"(~{needed} bastariam em teoria); revisar com o consumidor")})
            if w["environment"] != "prod" and w["cost_usd"] > 0 and runs[w["workload"]] >= 30:
                ops.append({"workload": w["workload"], "signal": "non_prod_high_frequency",
                            "detail": "ambiente não produtivo com execução diária ou mais; revisar necessidade"})
        if unallocated["total"] > 0:
            ops.append({"workload": "*", "signal": "unallocated_cost",
                        "detail": "há custo sem domínio responsável; etiquetar workloads (tags de domínio/produto)"})
        return ops
