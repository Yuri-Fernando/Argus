"""Gera DDL de governança do Unity Catalog a partir do contrato (somente geração; não aplica).

- tags de PII por coluna (``pii:`` no contrato);
- column mask para colunas PII (função SQL por tipo de PII, grupo ``pii_readers`` vê o valor);
- row filter por região (``region_access`` mapeia grupo -> regiões);
- grants mínimos por camada (Bronze restrito ao pipeline; Silver/Gold para consumo).

O SQL gerado NÃO foi executado em um workspace Databricks (sem workspace nesta base): trate
como template revisável. Nomes de catálogo/grupo vêm de parâmetros, nunca de segredos.
"""
from __future__ import annotations

import re

from .contracts import Contract

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z_0-9]*$")
MASKS = {
    "email": "CASE WHEN is_account_group_member('{readers}') THEN v "
             "ELSE concat('***@', substring_index(v, '@', -1)) END",
    "default": "CASE WHEN is_account_group_member('{readers}') THEN v ELSE '***' END",
}


def _check(*names: str) -> None:
    for n in names:
        if not _IDENT.match(n):
            raise ValueError(f"identificador inválido: {n!r}")


def generate(contract: Contract, catalog: str, schema: str, *, pii_readers: str = "pii_readers",
             pipeline_group: str = "migration_pipeline", consumers: str = "analysts",
             region_access: dict[str, list[str]] | None = None) -> str:
    _check(catalog, schema, pii_readers, pipeline_group, consumers)
    table = f"{catalog}.{schema}.{contract.name.split('.')[-1]}_silver"
    out = [f"-- Governança Unity Catalog para {contract.name} v{contract.version} (TEMPLATE, não aplicado)",
           f"GRANT USE CATALOG ON CATALOG {catalog} TO `{pipeline_group}`;",
           f"GRANT USE SCHEMA, CREATE TABLE, SELECT, MODIFY ON SCHEMA {catalog}.{schema} "
           f"TO `{pipeline_group}`;",
           f"GRANT USE CATALOG ON CATALOG {catalog} TO `{consumers}`;",
           f"GRANT USE SCHEMA ON SCHEMA {catalog}.{schema} TO `{consumers}`;",
           f"GRANT SELECT ON TABLE {table} TO `{consumers}`;",
           f"-- Bronze guarda o payload bruto (inclui PII): sem GRANT para `{consumers}`."]
    for col in contract.columns:
        if not col.pii:
            continue
        _check(col.name, col.pii)
        out.append(f"ALTER TABLE {table} ALTER COLUMN {col.name} SET TAGS ('pii' = '{col.pii}');")
        fn = f"{catalog}.{schema}.mask_{col.pii}"
        body = MASKS.get(col.pii, MASKS["default"]).format(readers=pii_readers)
        out.append(f"CREATE OR REPLACE FUNCTION {fn}(v STRING) RETURNS STRING RETURN {body};")
        out.append(f"ALTER TABLE {table} ALTER COLUMN {col.name} SET MASK {fn};")
    if region_access:
        conds = []
        for group, regions in sorted(region_access.items()):
            _check(group)
            if not all(re.fullmatch(r"[A-Z]{2}", r) for r in regions):
                raise ValueError("regiões devem ter 2 letras maiúsculas")
            lst = ", ".join(f"'{r}'" for r in sorted(regions))
            conds.append(f"(is_account_group_member('{group}') AND r IN ({lst}))")
        fn = f"{catalog}.{schema}.region_filter"
        out.append(f"CREATE OR REPLACE FUNCTION {fn}(r STRING) RETURNS BOOLEAN RETURN "
                   f"is_account_group_member('{pipeline_group}') OR " + " OR ".join(conds) + ";")
        out.append(f"ALTER TABLE {table} SET ROW FILTER {fn} ON (region);")
    return "\n".join(out) + "\n"


def mask_value(value: str | None, pii: str, can_read: bool) -> str | None:
    """Equivalente Python da máscara, usado nos testes de comportamento (não só do texto)."""
    if value is None or can_read:
        return value
    if pii == "email":
        return "***@" + value.rsplit("@", 1)[-1]
    return "***"
