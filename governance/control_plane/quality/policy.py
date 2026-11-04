"""Camada operacional sobre os resultados de qualidade existentes (sem novo motor de regras).

Reutiliza ``data_quality.contracts.validate_contract`` (violações de contrato) e o relatório
``data_quality/reports/dq_report.json`` do DQEngine. Adiciona SLAs (freshness, completude,
unicidade), severidade, SLI/SLO com janela e denominador explícitos e persistência das
observações para histórico.

Dados da fonte nunca são copiados para as evidências: só contagens, nomes de regra e limites.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from ..clock import Clock, iso
from ..store import ControlPlaneDB

POLICY_PATH = Path(__file__).resolve().parents[1] / "policies" / "quality_policy.yaml"


@dataclass
class Observation:
    dataset: str
    rule: str
    passed: bool
    severity: str
    observed_at: str
    value: Any = None
    threshold: Any = None
    evidence: dict[str, Any] = field(default_factory=dict)


class QualityPolicy:
    def __init__(self, raw: dict[str, Any]) -> None:
        self.raw = raw
        self.defaults = raw["defaults"]
        self.datasets: dict[str, dict[str, Any]] = raw.get("datasets", {})

    @classmethod
    def load(cls, path: Path | str | None = None) -> "QualityPolicy":
        return cls(yaml.safe_load(Path(path or POLICY_PATH).read_text(encoding="utf-8")))

    def severity(self, kind: str) -> str:
        return self.defaults["severity"][kind]

    def dataset(self, dataset: str) -> dict[str, Any]:
        return self.datasets.get(dataset, {})

    def escalation_minutes(self, severity: str) -> int:
        return int(self.defaults["escalation_minutes"][severity])

    @property
    def slo_target(self) -> float:
        return float(self.defaults["slo"]["target"])

    @property
    def window_days(self) -> int:
        return int(self.defaults["slo"]["window_days"])


def evaluate_dataframe(dataset: str, df: Any, contract: Any, policy: QualityPolicy,
                       now: datetime) -> list[Observation]:
    """Avalia um DataFrame (pandas) contra o contrato existente + SLAs da política."""
    from data_quality.contracts import validate_contract   # reutiliza o validador existente

    cfg = policy.dataset(dataset)
    at = iso(now)
    observations: list[Observation] = []

    result = validate_contract(contract, df)
    breaking = [{"field": v.field, "message": v.message} for v in result.breaking]
    observations.append(Observation(
        dataset, "contract", result.passed, policy.severity("contract"), at,
        value=len(breaking), threshold=0,
        evidence={"breaking": breaking, "warnings": len(result.warnings), "rows": int(len(df))}))

    if cfg.get("completeness_min") is not None and len(df):
        worst_col = max(df.columns, key=lambda c: float(df[c].isna().mean()))
        completeness = 1.0 - float(df[worst_col].isna().mean())
        observations.append(Observation(
            dataset, "completeness", completeness >= cfg["completeness_min"],
            policy.severity("completeness"), at, value=round(completeness, 4),
            threshold=cfg["completeness_min"], evidence={"worst_column": worst_col}))

    key = cfg.get("uniqueness_key")
    if key and key in df.columns and len(df):
        dup = int(df[key].duplicated().sum())
        observations.append(Observation(
            dataset, "uniqueness", dup == 0, policy.severity("uniqueness"), at, value=dup, threshold=0,
            evidence={"key": key, "duplicates": dup}))

    col, max_h = cfg.get("freshness_column"), cfg.get("freshness_max_hours")
    if col and max_h and col in df.columns and len(df):
        newest = df[col].max()
        age_h = (now - _to_dt(newest)).total_seconds() / 3600
        observations.append(Observation(
            dataset, "freshness", age_h <= max_h, policy.severity("freshness"), at,
            value=round(age_h, 2), threshold=max_h,
            evidence={"column": col, "newest": str(newest), "unit": "hours"}))
    return observations


def _to_dt(value: Any) -> datetime:
    import pandas as pd
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts.to_pydatetime()


def observations_from_dq_report(path: Path | str, policy: QualityPolicy) -> list[Observation]:
    """Converte ``dq_report.json`` (DQEngine) em observações — integra o pipeline atual."""
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    at = report["generated_at"]
    out: list[Observation] = []
    for table in report.get("tables", []):
        dataset = f"silver.{table['table_name']}"
        for rule in table.get("rules", []):
            kind = "dq_hard" if rule.get("severity") == "hard" else "dq_soft"
            label = f"dq:{rule['type']}" + (f":{rule['column']}" if rule.get("column") else "")
            out.append(Observation(
                dataset, label, rule.get("failed_count", 0) == 0, policy.severity(kind), at,
                value=rule.get("failed_count"), threshold=0,
                evidence={"description": rule.get("description"), "pass_rate": rule.get("pass_rate"),
                          "total_rows": rule.get("total_rows")}))
    return out


class QualityMonitor:
    def __init__(self, db: ControlPlaneDB, policy: QualityPolicy | None = None,
                 clock: Clock | None = None) -> None:
        self.db, self.policy, self.clock = db, policy or QualityPolicy.load(), clock or Clock()

    def record(self, observations: list[Observation]) -> None:
        self.db.conn.executemany(
            "INSERT INTO quality_observations (dataset, rule, observed_at, passed, value, threshold, "
            "severity, evidence_json) VALUES (?,?,?,?,?,?,?,?)",
            [(o.dataset, o.rule, o.observed_at, int(o.passed), json.dumps(o.value), json.dumps(o.threshold),
              o.severity, json.dumps(o.evidence, default=str)) for o in observations])
        self.db.conn.commit()

    def sli(self, dataset: str | None = None) -> dict[str, Any]:
        """SLI = verificações aprovadas / verificações executadas na janela; N/A sem denominador."""
        since = iso(self.clock.now() - timedelta(days=self.policy.window_days))
        sql = "SELECT COUNT(*) AS n, COALESCE(SUM(passed),0) AS ok FROM quality_observations WHERE observed_at >= ?"
        args: list[Any] = [since]
        if dataset:
            sql += " AND dataset = ?"
            args.append(dataset)
        row = self.db.conn.execute(sql, args).fetchone()
        n, ok = int(row["n"]), int(row["ok"])
        value = None if n == 0 else round(ok / n, 4)
        return {"dataset": dataset or "*", "numerator": ok, "denominator": n, "value": value,
                "target": self.policy.slo_target, "window_days": self.policy.window_days,
                "status": "N/A" if value is None else ("OK" if value >= self.policy.slo_target else "VIOLATED")}

    def datasets(self) -> list[str]:
        return [r[0] for r in self.db.conn.execute(
            "SELECT DISTINCT dataset FROM quality_observations ORDER BY dataset")]

    @staticmethod
    def failed(observations: list[Observation]) -> list[Observation]:
        return [o for o in observations if not o.passed]


__all__ = ["Observation", "QualityMonitor", "QualityPolicy", "evaluate_dataframe",
           "observations_from_dq_report"]
