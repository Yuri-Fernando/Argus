"""Assessment de scripts Teradata: inventário por objeto, complexidade, ondas e relatórios.

Tudo determinístico (sem LLM). A estimativa de esforço é uma heurística transparente
(horas por status/peso) para planejamento — não é medição nem promessa de prazo.
"""
from __future__ import annotations

import csv
import html
import io
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .sql_conversion.converter import AUTO, FAILED, MANUAL, REVIEW, Conversion, convert_statement
from .sql_conversion.rules import SEVERITY_ORDER, RULES
from .sql_conversion.splitter import split_script

# Horas-base por status (premissa editável; ver docs/migration/EVIDENCE.md).
EFFORT_HOURS = {AUTO: 0.5, REVIEW: 2.0, MANUAL: 8.0, FAILED: 4.0, "BTEQ": 1.0}
_RULE_SEVERITY = {r.feature: r.severity for r in RULES}
_OBJECT = re.compile(
    r"^\s*(?:CREATE|REPLACE)\s+(?:OR\s+REPLACE\s+)?(?:(?:SET|MULTISET|VOLATILE|GLOBAL\s+TEMPORARY)\s+)*"
    r"(TABLE|VIEW|PROCEDURE|MACRO|FUNCTION|JOIN\s+INDEX)\s+([A-Za-z_][A-Za-z_0-9.]*)", re.I)
_DML = re.compile(r"^\s*(?:WITH\b.*?\)\s*)?(INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO|SELECT|SEL|"
                  r"COLLECT\s+STAT\w*|EXEC\w*|LOCKING)\s*(?:ON\s+)?([A-Za-z_][A-Za-z_0-9.]*)?",
                  re.I | re.S)
_FROM = re.compile(r"(?<![A-Za-z0-9_])FROM\s+([A-Za-z_][A-Za-z_0-9.]*)", re.I)
_BTEQ_RUN = re.compile(r"^\.(?:RUN|IMPORT|EXPORT)\b", re.I)


@dataclass
class ObjectEntry:
    script: str
    line: int
    kind: str
    name: str
    status: str
    features: list[str]
    warnings: list[str]
    complexity: int
    wave: int
    effort_hours: float
    converted: str | None = None


@dataclass
class Assessment:
    scripts: int
    entries: list[ObjectEntry] = field(default_factory=list)

    def summary(self) -> dict[str, object]:
        by_status = Counter(e.status for e in self.entries)
        by_wave = Counter(e.wave for e in self.entries)
        features = Counter(f for e in self.entries for f in e.features)
        total = sum(e.effort_hours for e in self.entries)
        return {
            "scripts": self.scripts, "objects": len(self.entries),
            "by_status": dict(by_status), "by_wave": dict(sorted(by_wave.items())),
            "feature_frequency": dict(features.most_common()),
            "auto_conversion_rate": round(by_status.get(AUTO, 0) / len(self.entries), 3)
            if self.entries else 0.0,
            "effort_hours_estimate": round(total, 1),
            "effort_note": "Heurística de planejamento (horas por status), não medição.",
        }


def classify(unit_kind: str, text: str) -> tuple[str, str]:
    if unit_kind == "bteq":
        return "BTEQ", text.split()[0].upper()
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"--[^\n]*", " ", text).strip()
    match = _OBJECT.match(text)
    if match:
        return match.group(1).upper().replace("  ", " "), match.group(2)
    match = _DML.match(text)
    if match:
        verb = " ".join(match.group(1).split()).upper()
        if verb == "SEL":
            verb = "SELECT"
        target = match.group(2) or ""
        if verb == "SELECT" or verb == "LOCKING":
            target = _FROM.search(text).group(1) if _FROM.search(text) else ""
            verb = "SELECT"
        return ("STATEMENT", f"{verb} {target}".strip())
    return "STATEMENT", text.split()[0].upper() if text.split() else "?"


def complexity_score(conv: Conversion | None, text: str, unit_kind: str) -> int:
    if unit_kind == "bteq":
        return 1 if conv is None and not _BTEQ_RUN.match(text) else 5
    score = 1 + min(len(text) // 400, 4)
    if conv is None:
        return score
    score += sum(2 * SEVERITY_ORDER[_RULE_SEVERITY[f]] for f in conv.features if f in _RULE_SEVERITY)
    score += {AUTO: 0, REVIEW: 2, MANUAL: 5, FAILED: 4}[conv.status]
    return min(score, 20)


def wave_for(status: str, complexity: int) -> int:
    """Onda 1: automático e simples; 2: revisão; 3: redesenho manual/falhas."""
    if status in (MANUAL, FAILED) or complexity >= 12:
        return 3
    return 1 if status in (AUTO, "BTEQ") and complexity <= 4 else 2


def assess_script(name: str, script: str, target_schema: str | None = None) -> list[ObjectEntry]:
    entries: list[ObjectEntry] = []
    for unit in split_script(script):
        kind, obj = classify(unit.kind, unit.text)
        if unit.kind == "bteq":
            risky = bool(_BTEQ_RUN.match(unit.text)) or unit.text.upper().startswith(
                (".IF", ".GOTO", ".LABEL"))
            status = MANUAL if risky else "BTEQ"
            warn = (["Comando de controle BTEQ: orquestração vira tarefas/DAG do job; sem "
                     "conversão automática"] if risky else
                    ["Comando de sessão BTEQ: sem equivalente necessário no Databricks"])
            conv = Conversion(status, None, [], warn)
        else:
            conv = convert_statement(unit.text, target_schema)
        cx = complexity_score(conv, unit.text, unit.kind)
        entries.append(ObjectEntry(
            script=name, line=unit.line, kind=kind, name=obj, status=conv.status,
            features=conv.features, warnings=conv.warnings, complexity=cx,
            wave=wave_for(conv.status, cx), effort_hours=EFFORT_HOURS.get(conv.status, 4.0),
            converted=conv.converted))
    return entries


def assess_directory(root: Path, target_schema: str | None = None) -> Assessment:
    files = sorted(p for p in root.rglob("*") if p.suffix.lower() in {".sql", ".bteq", ".btq"})
    result = Assessment(scripts=len(files))
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        result.entries.extend(assess_script(str(path.relative_to(root)).replace("\\", "/"), text,
                                            target_schema))
    return result


# ------------------------------------------------------------------ relatórios


def to_json(a: Assessment) -> str:
    return json.dumps({"summary": a.summary(), "objects": [asdict(e) for e in a.entries]},
                      indent=2, ensure_ascii=False) + "\n"


def to_csv(a: Assessment) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["script", "line", "kind", "name", "status", "wave", "complexity",
                     "effort_hours", "features", "warnings"])
    for e in a.entries:
        writer.writerow([e.script, e.line, e.kind, e.name, e.status, e.wave, e.complexity,
                         e.effort_hours, ";".join(e.features), " | ".join(e.warnings)])
    return buf.getvalue()


def to_html(a: Assessment) -> str:
    s = a.summary()
    rows = "".join(
        f"<tr class='{e.status.lower()}'><td>{html.escape(e.script)}:{e.line}</td>"
        f"<td>{html.escape(e.kind)}</td><td>{html.escape(e.name)}</td><td>{e.status}</td>"
        f"<td>{e.wave}</td><td>{e.complexity}</td><td>{html.escape(', '.join(e.features))}</td>"
        f"<td>{html.escape(' | '.join(e.warnings))}</td></tr>" for e in a.entries)
    status = "".join(f"<li><b>{k}</b>: {v}</li>" for k, v in s["by_status"].items())  # type: ignore[union-attr]
    return f"""<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<title>Relatório de migração Teradata → Databricks</title>
<style>:root{{color-scheme:light dark}}body{{font:14px system-ui;margin:2rem;max-width:1200px}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #8884;padding:4px 8px;text-align:left;vertical-align:top}}
tr.auto td:nth-child(4){{color:#0a7d33}}tr.manual td:nth-child(4),tr.failed td:nth-child(4){{color:#c0392b}}
tr.review td:nth-child(4){{color:#b9770e}}</style>
<h1>Relatório de migração Teradata → Databricks</h1>
<p>{s['objects']} objetos em {s['scripts']} script(s). Taxa de conversão automática:
{s['auto_conversion_rate']:.0%}. Esforço estimado: {s['effort_hours_estimate']} h
(heurística de planejamento, não medição). Todo SQL convertido exige revisão e teste diferencial.</p>
<ul>{status}</ul>
<table><tr><th>Origem</th><th>Tipo</th><th>Objeto</th><th>Status</th><th>Onda</th>
<th>Complex.</th><th>Construções</th><th>Avisos</th></tr>{rows}</table></html>
"""


def write_reports(a: Assessment, out: Path) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    paths = {"json": out / "assessment.json", "csv": out / "objects.csv",
             "html": out / "assessment.html"}
    paths["json"].write_text(to_json(a), encoding="utf-8")
    paths["csv"].write_text(to_csv(a), encoding="utf-8", newline="")
    paths["html"].write_text(to_html(a), encoding="utf-8")
    return paths


def plan_waves(a: Assessment) -> dict[int, dict[str, object]]:
    waves: dict[int, dict[str, object]] = {}
    for e in a.entries:
        w = waves.setdefault(e.wave, {"objects": 0, "effort_hours": 0.0, "items": []})
        w["objects"] = int(w["objects"]) + 1  # type: ignore[arg-type]
        w["effort_hours"] = round(float(w["effort_hours"]) + e.effort_hours, 1)  # type: ignore[arg-type]
        w["items"].append(f"{e.script}:{e.line} {e.kind} {e.name} [{e.status}]")  # type: ignore[union-attr]
    return dict(sorted(waves.items()))
