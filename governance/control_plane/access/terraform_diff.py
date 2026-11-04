"""Relatório de diferenças entre privilégios **pretendidos** (policies/rbac.yaml ->
unity_catalog_intent) e **declarados** no Terraform (terraform/modules/databricks).

Lê apenas arquivos ``.tf`` (parser textual dos blocos ``databricks_grants``). Importante:
- "declarado" é o que está no código de IaC; este repositório nunca executou ``terraform apply``
  contra um workspace, então **não** afirma o que foi efetivamente concedido no Databricks;
- grants no nível do catálogo herdam para todos os schemas (semântica do Unity Catalog), e o
  relatório expande essa herança para comparar com a intenção por schema.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[3]
TF_DIR = ROOT / "terraform" / "modules" / "databricks"
POLICY = Path(__file__).resolve().parents[1] / "policies" / "rbac.yaml"

_GROUP = re.compile(r'resource\s+"databricks_group"\s+"(?P<res>\w+)"\s*\{[^}]*?display_name\s*=\s*"(?P<name>[^"]+)"', re.S)
_GRANTS = re.compile(r'resource\s+"databricks_grants"\s+"\w+"\s*\{(?P<body>.*?)\n\}', re.S)
_TARGET = re.compile(r"^\s*(catalog|schema|table)\s*=", re.M)
_GRANT_BLOCK = re.compile(r"grant\s*\{(?P<g>[^}]*)\}", re.S)
_PRINCIPAL = re.compile(r"principal\s*=\s*(?P<p>[^\n]+)")
_PRIVS = re.compile(r"privileges\s*=\s*\[(?P<v>[^\]]*)\]")


def parse_declared(tf_dir: Path = TF_DIR) -> list[dict[str, Any]]:
    groups: dict[str, str] = {}
    texts = [p.read_text(encoding="utf-8") for p in sorted(tf_dir.rglob("*.tf"))]
    for text in texts:
        for m in _GROUP.finditer(text):
            groups[m["res"]] = m["name"]
    declared: list[dict[str, Any]] = []
    for text in texts:
        for m in _GRANTS.finditer(text):
            body = m["body"]
            target = _TARGET.search(body)
            securable = target.group(1) if target else "unknown"
            for g in _GRANT_BLOCK.finditer(body):
                principal_expr = _PRINCIPAL.search(g["g"])
                privs = _PRIVS.search(g["g"])
                if not principal_expr or not privs:
                    continue
                expr = principal_expr["p"].strip()
                ref = re.search(r"databricks_group\.(\w+)\.display_name", expr)
                principal = groups.get(ref.group(1), expr) if ref else expr.strip('"')
                declared.append({
                    "securable": securable, "principal": principal,
                    "privileges": sorted(v.strip().strip('"') for v in privs["v"].split(",") if v.strip())})
    return declared


def _expand_declared(declared: list[dict[str, Any]], schemas: list[str]) -> set[tuple[str, str, str]]:
    """(grupo, escopo, privilégio): escopo = 'catalog' ou nome do schema; catálogo herda p/ schemas."""
    out: set[tuple[str, str, str]] = set()
    for d in declared:
        for priv in d["privileges"]:
            if d["securable"] == "catalog":
                if priv == "USE_CATALOG":
                    out.add((d["principal"], "catalog", priv))
                else:  # privilégio de catálogo herda para todos os schemas
                    for s in schemas:
                        out.add((d["principal"], s, priv))
            elif d["securable"] == "schema":
                out.add((d["principal"], "schema:?", priv))
    return out


def _expand_intent(intent: dict[str, Any]) -> set[tuple[str, str, str]]:
    out: set[tuple[str, str, str]] = set()
    for group, spec in intent["groups"].items():
        for priv in spec.get("catalog", []):
            out.add((group, "catalog", priv))
        for schema, privs in spec.get("schemas", {}).items():
            for priv in privs:
                out.add((group, schema, priv))
    return out


def diff(tf_dir: Path = TF_DIR, policy_path: Path = POLICY) -> dict[str, Any]:
    policy = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
    intent = policy["unity_catalog_intent"]
    schemas = intent["schemas"]
    declared_raw = parse_declared(tf_dir)
    declared = _expand_declared(declared_raw, schemas)
    intended = _expand_intent(intent)
    fmt = lambda s: [{"group": g, "scope": sc, "privilege": p} for g, sc, p in sorted(s)]  # noqa: E731
    excess = declared - intended
    missing = intended - declared
    by_group: dict[str, dict[str, Any]] = {}
    for g, scope, priv in sorted(excess):
        entry = by_group.setdefault(g, {"schemas_beyond_intent": [], "privileges": set()})
        if scope not in entry["schemas_beyond_intent"]:
            entry["schemas_beyond_intent"].append(scope)
        entry["privileges"].add(priv)
    catalog_level = [d for d in declared_raw if d["securable"] == "catalog"
                     and set(d["privileges"]) - {"USE_CATALOG"}]
    return {
        "status": "COMPUTED_FROM_IAC_ONLY",
        "disclaimer": ("Compara a intenção (rbac.yaml) com o que o Terraform DECLARA. Nenhum "
                       "`terraform apply` foi executado: não representa o estado efetivo do workspace."),
        "catalog": intent["catalog"],
        "declared_grants": declared_raw,
        "excess_privileges": fmt(excess),
        "excess_by_group": {g: {"schemas_beyond_intent": v["schemas_beyond_intent"],
                                "privileges": sorted(v["privileges"])} for g, v in by_group.items()},
        "catalog_level_grants_inheriting_all_schemas": [
            {"group": d["principal"], "privileges": d["privileges"]} for d in catalog_level],
        "missing_privileges": fmt(missing),
        "intended_groups_without_terraform_group": sorted(
            {g for g, _, _ in intended} - {d["principal"] for d in declared_raw}),
        "aligned": not excess and not missing,
    }
