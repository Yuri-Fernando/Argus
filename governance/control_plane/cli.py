"""CLI do control plane: ``python -m governance.control_plane <comando>`` (ou ``argus-gov``).

Códigos de saída: 0 ok · 2 achado que exige atenção (auditoria adulterada, Terraform fora da
intenção) · 3 provedor de catálogo indisponível · 4 erro de entrada.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .app import DEFAULT_DB, ControlPlane
from .catalog.local import LocalCatalogProvider
from .catalog.openmetadata import OpenMetadataProvider
from .catalog.provider import CatalogProvider, ProviderUnavailable
from .catalog.unity import UnityCatalogProvider

PROVIDERS = {"local": LocalCatalogProvider, "unity": UnityCatalogProvider, "openmetadata": OpenMetadataProvider}
REPORTS = Path(__file__).parent / "reports"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="argus-gov", description="Argus Governance Control Plane")
    p.add_argument("--db", type=Path, default=None,
                   help="SQLite do control plane (padrão: data/governance/control_plane.db se existir, senão memória)")
    p.add_argument("--provider", choices=sorted(PROVIDERS), default="local")
    sub = p.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="Cenário integrado (13 passos) + relatório de auditoria")
    demo.add_argument("--out", type=Path, default=REPORTS)
    demo.add_argument("--db-file", type=Path, default=None, help="persiste o estado da demo (para o dashboard)")

    cat = sub.add_parser("catalog", help="Consultas ao catálogo")
    csub = cat.add_subparsers(dest="action", required=True)
    csub.add_parser("list")
    csub.add_parser("pending")
    show = csub.add_parser("show")
    show.add_argument("asset_id")
    search = csub.add_parser("search")
    search.add_argument("text")

    sub.add_parser("provider-status", help="Disponibilidade de cada provedor de catálogo")
    sub.add_parser("terraform-diff", help="Privilégios pretendidos x declarados no Terraform")

    lin = sub.add_parser("impact", help="Análise de impacto de mudança de coluna")
    lin.add_argument("asset_id")
    lin.add_argument("column")
    sub.add_parser("lineage-mermaid", help="Grafo de dependências em Mermaid")

    fin = sub.add_parser("finops", help="Showback mensal sintético")
    fin.add_argument("month", help="AAAA-MM")

    sub.add_parser("ai-review", help="Revisão do inventário de IA")
    kp = sub.add_parser("kpis", help="KPIs de governança")
    kp.add_argument("--month", default=None)
    sub.add_parser("audit-verify", help="Verifica a cadeia de hash da auditoria")
    return p


def _print(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return _run(args)
    except ProviderUnavailable as exc:
        print(f"PROVEDOR INDISPONÍVEL: {exc}", file=sys.stderr)
        return 3
    except (ValueError, KeyError, FileNotFoundError) as exc:
        print(f"ERRO: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4


def _run(args: argparse.Namespace) -> int:
    if args.command == "demo":
        from .scenario import run_scenario, write_reports
        result = run_scenario(args.db_file or ":memory:")
        paths = write_reports(result, args.out)
        _print({"steps": len(result["steps"]), "audit": result["audit"],
                "controls_that_acted": result["controls_that_acted"],
                "reports": {k: str(v) for k, v in paths.items()}})
        return 0 if result["audit"]["ok"] else 2
    if args.command == "terraform-diff":
        from .access import terraform_diff
        d = terraform_diff.diff()
        _print(d)
        return 0 if d["aligned"] else 2

    provider: CatalogProvider = PROVIDERS[args.provider]()
    db_path = args.db or (DEFAULT_DB if DEFAULT_DB.exists() else ":memory:")
    cp = ControlPlane(db_path, provider=provider)
    try:
        if args.command == "provider-status":
            _print({n: vars(cls().status()) for n, cls in PROVIDERS.items()})
        elif args.command == "catalog":
            _catalog(cp, args)
        elif args.command == "impact":
            cp.load_default_lineage_events()
            _print(cp.build_graph().impact_of_column_change(args.asset_id, args.column))
        elif args.command == "lineage-mermaid":
            cp.load_default_lineage_events()
            print(cp.build_graph().to_mermaid())
        elif args.command == "finops":
            _print(cp.showback(args.month))
        elif args.command == "ai-review":
            _print(cp.ai.review())
        elif args.command == "kpis":
            cp.load_default_lineage_events()
            _print([k.to_dict() for k in cp.kpis(args.month)])
        elif args.command == "audit-verify":
            res = cp.audit.verify()
            _print(res)
            return 0 if res["ok"] else 2
        return 0
    finally:
        cp.close()


def _catalog(cp: ControlPlane, args: argparse.Namespace) -> None:
    if args.action == "list":
        _print([{"asset_id": a.asset_id, "type": a.asset_type.value, "state": a.state.value,
                 "owner": a.data_owner, "steward": a.data_steward,
                 "classification": a.classification.value if a.classification else None}
                for a in cp.catalog.list_assets()])
    elif args.action == "pending":
        _print({"pending": cp.catalog.pending(), "coverage": cp.catalog.coverage()})
    elif args.action == "show":
        asset = cp.catalog.get(args.asset_id)
        if asset is None:
            raise KeyError(args.asset_id)
        _print({**asset.to_dict(), "issues": [i.to_dict() for i in cp.catalog.validate(asset)]})
    elif args.action == "search":
        _print([a.asset_id for a in cp.catalog.search(args.text)])


if __name__ == "__main__":
    raise SystemExit(main())
