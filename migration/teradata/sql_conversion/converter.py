"""Conversão Teradata -> Databricks SQL por statement, conservadora e determinística.

Fluxo por statement:
1. detecta construções Teradata (``rules.py``); qualquer regra ``manual`` bloqueia a conversão;
2. reescritas determinísticas próprias: ``COLLECT STATISTICS`` -> ``ANALYZE TABLE`` e
   ``CREATE [SET|MULTISET] TABLE`` -> DDL Delta via AST + ``type_mapping``;
3. demais statements: SQLGlot (``unsupported_level=RAISE``) Teradata -> Databricks;
4. guarda pós-transpilação: rejeita saídas que o SQLGlot produz sem erro mas que são
   inválidas ou semanticamente erradas (fallback para Command, TABLESAMPLE vazio, lambda
   tautológica, frase FORMAT, funções só do Teradata) e exige que a saída re-parseie no
   dialeto Databricks.

Status: AUTO (convertido, baixo risco), REVIEW (convertido com risco semântico), MANUAL
(bloqueado, com orientação), FAILED (parser não conseguiu). Todo resultado exige revisão
humana e teste diferencial antes de produção — não existe "conversão certificada" aqui.
LLM não é usado na conversão.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .rules import detect
from .type_mapping import map_type

AUTO, REVIEW, MANUAL, FAILED = "AUTO", "REVIEW", "MANUAL", "FAILED"
_TD_ONLY_IN_OUTPUT = re.compile(
    r"(?<![A-Za-z0-9_])(?:INDEX|OREPLACE|OTRANSLATE|STRTOK|HASHROW|HASHBUCKET|HASHAMP|NVP)\s*\(",
    re.I)
_TAUTOLOGY = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z_0-9]*)\s*->\s*\1\s*=\s*\1"
                        r"(?![A-Za-z0-9_])")


@dataclass
class Conversion:
    status: str
    converted: str | None
    features: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def requires_review(self) -> bool:
        return True


def _sqlglot():
    try:
        import sqlglot
        from sqlglot import exp
        from sqlglot.errors import ErrorLevel
    except ImportError:  # pragma: no cover - dependência opcional
        return None
    return sqlglot, exp, ErrorLevel


def guard_output(source_tree, output: str) -> list[str]:
    """Problemas conhecidos em saídas do SQLGlot que não levantam erro."""
    problems: list[str] = []
    lib = _sqlglot()
    if lib and source_tree is not None and isinstance(source_tree, lib[1].Command):
        problems.append("SQLGlot não entendeu a sintaxe e caiu para Command (texto repassado)")
    if re.search(r"TABLESAMPLE\s*\(\s*\)", output, re.I):
        problems.append("TABLESAMPLE vazio gerado a partir de SAMPLE")
    if _TAUTOLOGY.search(output):
        problems.append("Lambda tautológica (x -> x = x) — conversão semanticamente errada")
    if re.search(r"FORMAT\s+'", output, re.I):
        problems.append("Frase FORMAT do Teradata repassada sem conversão")
    match = _TD_ONLY_IN_OUTPUT.search(output)
    if match:
        problems.append(f"Função específica do Teradata na saída: {match.group(0).rstrip('(')}")
    if re.search(r"(?<![A-Za-z0-9_])(?:MULTISET|PRIMARY\s+INDEX)(?![A-Za-z0-9_])", output, re.I):
        problems.append("Cláusula física do Teradata na saída")
    return problems


def convert_statement(sql: str, target_schema: str | None = None) -> Conversion:
    rules = detect(sql)
    features = [r.feature for r in rules]
    warnings = [f"{r.feature}: {r.guidance}" for r in rules if r.severity != "info"]
    manual = [r for r in rules if r.severity == "manual"]
    has_review = any(r.severity == "review" for r in rules)

    if "COLLECT_STATISTICS" in features and not manual:
        rewritten = rewrite_collect_statistics(sql)
        if rewritten:
            return Conversion(AUTO, rewritten, features, warnings)
        return Conversion(MANUAL, None, features,
                          warnings + ["COLLECT STATISTICS em forma não reconhecida"])
    if manual:
        return Conversion(MANUAL, None, features, warnings)

    lib = _sqlglot()
    if lib is None:
        return Conversion(FAILED, None, features,
                          warnings + ["Instale sqlglot (extra migration) para converter"])
    sqlglot, exp, ErrorLevel = lib
    try:
        tree = sqlglot.parse_one(sql, read="teradata")
    except Exception as exc:  # noqa: BLE001 - qualquer erro de parser vira FAILED explícito
        return Conversion(FAILED, None, features, warnings + [f"Parser Teradata: {_short(exc)}"])

    if isinstance(tree, exp.Create) and str(tree.args.get("kind", "")).upper() == "TABLE" \
            and tree.args.get("expression") is None:
        return convert_create_table(tree, sql, features, warnings, target_schema)

    try:
        output = sqlglot.transpile(sql, read="teradata", write="databricks", pretty=True,
                                   unsupported_level=ErrorLevel.RAISE)
    except Exception as exc:  # noqa: BLE001
        return Conversion(FAILED, None, features, warnings + [f"Transpilação: {_short(exc)}"])
    converted = ";\n".join(s for s in output if s.strip())
    if not converted:
        return Conversion(FAILED, None, features, warnings + ["Nenhum statement gerado"])
    problems = guard_output(tree, converted)
    if problems:
        return Conversion(MANUAL, None, features, warnings + problems)
    try:
        sqlglot.parse_one(converted, read="databricks")
    except Exception as exc:  # noqa: BLE001
        return Conversion(FAILED, None, features,
                          warnings + [f"Saída não re-parseia no dialeto Databricks: {_short(exc)}"])
    return Conversion(REVIEW if has_review else AUTO, converted + ";", features, warnings)


def convert_create_table(tree, sql: str, features: list[str], warnings: list[str],
                         target_schema: str | None) -> Conversion:
    """CREATE [SET|MULTISET] TABLE -> CREATE TABLE ... USING DELTA, coluna a coluna."""
    from sqlglot import exp

    schema = tree.this
    table = schema.this if isinstance(schema, exp.Schema) else schema
    source_name = ".".join(p for p in (table.db, table.name) if p)
    db = (target_schema or table.db or "default").lower()
    target = f"{db}.{table.name.lower()}"
    lines: list[str] = []
    status = REVIEW if any(w.split(":")[0] in {"SET_TABLE", "UNIQUE_PRIMARY_INDEX",
                                               "PRIMARY_INDEX", "PARTITIONED_PRIMARY_INDEX",
                                               "CASESPECIFIC", "IDENTITY_COLUMN"}
                           for w in warnings) else AUTO
    if "MULTISET_TABLE" not in features and "SET_TABLE" not in features:
        warnings.append("DEFAULT_SET_TABLE: em modo TERA, CREATE TABLE sem MULTISET cria tabela "
                        "SET (duplicatas descartadas); confirmar o modo da sessão de origem.")
        status = REVIEW
    for column in schema.expressions if isinstance(schema, exp.Schema) else []:
        if not isinstance(column, exp.ColumnDef):
            continue
        kind = column.args.get("kind")
        mapping = map_type(kind.sql("teradata") if kind is not None else "")
        if mapping.target is None:
            warnings.append(f"Coluna {column.name}: {mapping.note}")
            return Conversion(MANUAL, None, features, warnings)
        if mapping.severity == "review":
            status = REVIEW
            warnings.append(f"Coluna {column.name} ({mapping.source}): {mapping.note}")
        parts = [f"  {column.name.lower()} {mapping.target}"]
        for constraint in column.args.get("constraints") or []:
            text = constraint.sql("teradata").upper()
            if text == "NOT NULL":
                parts.append("NOT NULL")
            elif text.startswith("TITLE"):
                title = constraint.sql("teradata")[5:].strip()
                parts.append(f"COMMENT {title}")
            elif text.startswith("DEFAULT"):
                status = REVIEW
                warnings.append(f"Coluna {column.name}: {constraint.sql('teradata')} removido "
                                "(defaults exigem a table feature allowColumnDefaults)")
            elif text.startswith(("COMPRESS", "FORMAT", "CHARACTER SET", "NOT CASESPECIFIC",
                                  "CASESPECIFIC", "UPPERCASE")):
                pass  # compressão/apresentação/charset: sem efeito no Delta (registrado abaixo)
            else:
                status = REVIEW
                warnings.append(f"Coluna {column.name}: atributo {constraint.sql('teradata')} "
                                "não convertido")
        lines.append(" ".join(parts))
    if not lines:
        return Conversion(FAILED, None, features, warnings + ["Nenhuma coluna reconhecida"])
    dropped = [f for f in features if f in {"PRIMARY_INDEX", "UNIQUE_PRIMARY_INDEX",
                                            "PARTITIONED_PRIMARY_INDEX"}]
    header = f"-- Origem: {source_name}"
    if dropped:
        header += f" ({', '.join(dropped)} descartado(s): layout vem do optimization advisor)"
    ddl = (f"{header}\nCREATE TABLE IF NOT EXISTS {target} (\n" + ",\n".join(lines)
           + f"\n) USING DELTA\nTBLPROPERTIES ('argus.migration.source' = '{source_name}');")
    return Conversion(status, ddl, features, warnings)


_STATS_TABLE = re.compile(r"(?<![A-Za-z0-9_])ON\s+(?:TEMPORARY\s+)?([A-Za-z_][A-Za-z_0-9.]*)", re.I)
_STATS_COLUMNS = re.compile(r"(?<![A-Za-z0-9_])(?:COLUMN|INDEX)\s*(\([^)]*\)|[A-Za-z_][A-Za-z_0-9]*)",
                            re.I)


def rewrite_collect_statistics(sql: str) -> str | None:
    table = _STATS_TABLE.search(sql)
    if not table:
        return None
    columns: list[str] = []
    for match in _STATS_COLUMNS.finditer(sql):
        for name in match.group(1).strip("()").split(","):
            name = name.strip()
            if name and name not in columns:
                columns.append(name.lower())
    target = table.group(1).lower()
    if columns:
        return f"ANALYZE TABLE {target} COMPUTE STATISTICS FOR COLUMNS {', '.join(columns)};"
    return f"ANALYZE TABLE {target} COMPUTE STATISTICS;"


def _short(exc: Exception) -> str:
    return " ".join(f"{type(exc).__name__}: {exc}".split())[:240]
