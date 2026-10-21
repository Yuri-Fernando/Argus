"""CLI da migration factory: inventory | plan | convert | validate | execute | demo.

Códigos de saída: 0 ok · 2 reconciliação/gate reprovado · 3 conversão com itens bloqueados ·
4 erro de entrada/contrato/integridade.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .assessment import Assessment, assess_directory, plan_waves, write_reports
from .contracts import DEFAULT_CONTRACT, ContractError, load_contract
from .model import IntegrityError

FIXTURES = Path(__file__).parent / "fixtures" / "legacy_sql"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="argus-migrate",
                                description="Argus Teradata Modernization — migration factory")
    sub = p.add_subparsers(dest="command", required=True)

    inv = sub.add_parser("inventory", help="Inventário de scripts SQL/BTEQ (ou catálogo DBC com --dbc)")
    inv.add_argument("source", type=Path, nargs="?", default=FIXTURES)
    inv.add_argument("--dbc", metavar="DATABASE", help="Lê o catálogo DBC real (requer teradatasql)")
    inv.add_argument("--output", type=Path, default=Path(".migration/report"))

    pl = sub.add_parser("plan", help="Ondas de migração e estimativa a partir do assessment")
    pl.add_argument("source", type=Path, nargs="?", default=FIXTURES)

    cv = sub.add_parser("convert", help="Converte scripts; itens MANUAL/FAILED ficam bloqueados")
    cv.add_argument("source", type=Path, nargs="?", default=FIXTURES)
    cv.add_argument("--output", type=Path, default=Path(".migration/converted"))
    cv.add_argument("--schema", help="Schema/catálogo alvo para CREATE TABLE")

    va = sub.add_parser("validate", help="Valida um batch contra o contrato (sem escrever nada)")
    va.add_argument("manifest", type=Path)
    va.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)

    ex = sub.add_parser("execute", help="Roda o DAG sobre um diretório de unload com manifestos")
    ex.add_argument("source", type=Path)
    ex.add_argument("--workdir", type=Path, default=Path(".migration/run"))
    ex.add_argument("--engine", choices=("sqlite", "delta"), default="sqlite")
    ex.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    ex.add_argument("--gap-policy", choices=("fail", "record"))

    de = sub.add_parser("demo", help="Gera unload sintético e executa o DAG de ponta a ponta")
    de.add_argument("--scenario", choices=("clean", "late", "dirty"), default="clean")
    de.add_argument("--engine", choices=("sqlite", "delta"), default="sqlite")
    de.add_argument("--rows", type=int, default=12)
    de.add_argument("--output", type=Path, default=Path(".migration/demo"))
    return p


def _assess(source: Path, schema: str | None = None) -> Assessment:
    if not source.exists():
        raise FileNotFoundError(source)
    return assess_directory(source, schema)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return _dispatch(args)
    except (ContractError, IntegrityError, FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"ERRO: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "inventory":
        if args.dbc:
            from .extraction.dbc_inventory import inventory
            print(json.dumps(inventory(args.dbc), indent=2, ensure_ascii=False, default=str))
            return 0
        a = _assess(args.source)
        paths = write_reports(a, args.output)
        print(json.dumps({"summary": a.summary(), "reports": {k: str(v) for k, v in paths.items()}},
                         indent=2, ensure_ascii=False))
        return 0
    if args.command == "plan":
        a = _assess(args.source)
        print(json.dumps({"summary": a.summary(), "waves": plan_waves(a)}, indent=2,
                         ensure_ascii=False))
        return 0
    if args.command == "convert":
        a = _assess(args.source, args.schema)
        args.output.mkdir(parents=True, exist_ok=True)
        blocked = 0
        by_script: dict[str, list[str]] = {}
        for e in a.entries:
            if e.converted:
                by_script.setdefault(e.script, []).append(
                    f"-- {e.script}:{e.line} [{e.status}]\n{e.converted}")
            elif e.status in ("MANUAL", "FAILED"):
                blocked += 1
                by_script.setdefault(e.script, []).append(
                    f"-- {e.script}:{e.line} [{e.status}] BLOQUEADO: {e.name}\n"
                    + "".join(f"--   {w}\n" for w in e.warnings))
        for script, parts in by_script.items():
            target = args.output / (Path(script).stem + ".databricks.sql")
            target.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
        print(json.dumps({"summary": a.summary(), "blocked_objects": blocked,
                          "output": str(args.output)}, indent=2, ensure_ascii=False))
        return 3 if blocked else 0
    if args.command == "validate":
        from .model import load_batch
        batch = load_batch(args.manifest, load_contract(args.contract))
        print(json.dumps({
            "batch_id": batch.batch_id, "kind": batch.manifest.kind,
            "rows_in_manifest": batch.manifest.total_rows, "valid_events": len(batch.events),
            "duplicate_rows": batch.duplicate_rows, "quarantined": len(batch.quarantined),
            "quarantine_samples": [{"line": q.line, "reasons": list(q.reasons)}
                                   for q in batch.quarantined[:10]],
            "drift": batch.drift.as_dict()}, indent=2, ensure_ascii=False))
        return 0 if not batch.quarantined else 2
    if args.command in ("execute", "demo"):
        from .pipeline import run_pipeline
        contract = load_contract(getattr(args, "contract", DEFAULT_CONTRACT))
        if args.command == "demo":
            from .seed import generate
            source = args.output / "source"
            generate(source, contract, rows=args.rows, scenario=args.scenario)
            workdir = args.output / "work"
            gap_policy = "record" if args.scenario == "late" else None
        else:
            source, workdir, gap_policy = args.source, args.workdir, args.gap_policy
        result = run_pipeline(source, workdir, contract, engine=args.engine, gap_policy=gap_policy)
        rec = result["reconciliation"]
        print(json.dumps({"engine": result["engine"], "tasks": result["tasks"],
                          "passed": rec["passed"], "gate_reasons": rec["gate_reasons"],
                          "gold_publication_version": result["gold_publication_version"],
                          "report": str(workdir / "reconciliation.json")}, indent=2,
                         ensure_ascii=False))
        return 0 if rec["passed"] else 2
    return 4


if __name__ == "__main__":
    raise SystemExit(main())
