"""Catálogo de construções Teradata e como cada uma afeta a migração para Databricks.

Severidade:
- ``info``: suportado/convertido deterministicamente (ainda passa por revisão humana);
- ``review``: converte, mas a semântica pode mudar — exige revisão e teste diferencial;
- ``manual``: não há conversão confiável; o objeto é bloqueado com orientação de redesenho.

Várias regras ``manual`` existem porque o SQLGlot (29.x, medido nesta base) gera SQL
inválido ou semanticamente errado sem levantar erro — ver tests/migration/test_sql_conversion.py.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_L = r"(?<![A-Za-z0-9_])"   # fronteira de palavra à esquerda (sem usar \b)
_R = r"(?![A-Za-z0-9_])"    # fronteira de palavra à direita


@dataclass(frozen=True)
class Rule:
    feature: str
    pattern: re.Pattern[str]
    severity: str
    guidance: str


def _rule(feature: str, pattern: str, severity: str, guidance: str) -> Rule:
    return Rule(feature, re.compile(pattern, re.I | re.M), severity, guidance)


RULES: tuple[Rule, ...] = (
    _rule("STORED_PROCEDURE", _L + r"(?:CREATE|REPLACE)\s+(?:OR\s+REPLACE\s+)?PROCEDURE" + _R,
          "manual", "Reescrever como SQL scripting, notebook ou tarefas do job; sem conversão "
                    "automática de lógica procedural."),
    _rule("MACRO", _L + r"(?:CREATE|REPLACE)\s+MACRO" + _R, "manual",
          "Macro vira view, SQL UDF ou tarefa parametrizada; parâmetros :p exigem redesenho."),
    _rule("EXEC_MACRO", r"^\s*EXEC(?:UTE)?\s+[A-Za-z_]", "manual",
          "Chamada de macro: substituir pelo objeto que a macro virou."),
    _rule("VOLATILE_TABLE", _L + r"VOLATILE\s+(?:MULTISET\s+|SET\s+)?TABLE" + _R, "manual",
          "Tabela de sessão: usar TEMP VIEW, CTE ou tabela de staging com ciclo de vida."),
    _rule("GLOBAL_TEMPORARY", _L + r"GLOBAL\s+TEMPORARY" + _R, "manual",
          "GTT: substituir por staging Delta com limpeza explícita."),
    _rule("SET_TABLE", _L + r"CREATE\s+SET\s+TABLE" + _R, "review",
          "SET descarta linhas duplicadas silenciosamente; garantir dedupe no pipeline."),
    _rule("MULTISET_TABLE", _L + r"CREATE\s+MULTISET\s+TABLE" + _R, "info",
          "MULTISET equivale à semântica padrão de tabela Delta."),
    _rule("UNIQUE_PRIMARY_INDEX", _L + r"UNIQUE\s+PRIMARY\s+INDEX" + _R, "review",
          "UPI garante unicidade na origem; Delta não impõe PK — validar unicidade na "
          "reconciliação/MERGE."),
    _rule("PRIMARY_INDEX", _L + r"PRIMARY\s+INDEX" + _R, "review",
          "PI é distribuição física (hash por AMP), não chave nem partição: descartado; layout "
          "decidido pelo optimization advisor."),
    _rule("PARTITIONED_PRIMARY_INDEX", _L + r"PARTITION\s+BY\s+(?:RANGE_N|CASE_N)" + _R, "review",
          "PPI: avaliar liquid clustering ou partição por data de baixa cardinalidade."),
    _rule("SECONDARY_INDEX", _L + r"CREATE\s+(?:UNIQUE\s+)?INDEX" + _R, "review",
          "Delta não tem índice secundário; avaliar clustering/bloom filter conforme consultas."),
    _rule("JOIN_INDEX", _L + r"JOIN\s+INDEX" + _R, "manual",
          "Join index: materialized view ou tabela Gold mantida pelo pipeline."),
    _rule("COLLECT_STATISTICS", _L + r"COLLECT\s+(?:STATISTICS|STATS|STAT)" + _R, "info",
          "Reescrito deterministicamente para ANALYZE TABLE ... COMPUTE STATISTICS."),
    _rule("QUALIFY", _L + r"QUALIFY" + _R, "info", "QUALIFY é suportado no Databricks SQL."),
    _rule("TOP_WITH_TIES", _L + r"TOP\s+\d+\s+(?:PERCENT\s+)?WITH\s+TIES" + _R, "manual",
          "TOP ... WITH TIES não tem LIMIT equivalente; usar RANK() + QUALIFY."),
    _rule("TOP_N", _L + r"SELECT\s+TOP\s+\d+" + _R, "info",
          "TOP n vira LIMIT n; sem ORDER BY o resultado é não determinístico nas duas plataformas."),
    _rule("SAMPLE", _L + r"SAMPLE\s+(?:RANDOMIZED\s+ALLOCATION\s+)?[0-9.]+", "manual",
          "SQLGlot gera TABLESAMPLE () inválido. SAMPLE n = n linhas aleatórias: usar "
          "TABLESAMPLE (n ROWS) ou ORDER BY rand() LIMIT n, aceitando outra distribuição."),
    _rule("CAST_FORMAT", _L + r"AS\s+[A-Z]+(?:\s*\([^)]*\))?\s+FORMAT\s+'", "manual",
          "CAST ... FORMAT controla parsing/apresentação; SQLGlot descarta o formato "
          "(CAST(x AS DATE FORMAT ...) vira TO_DATE(x)). Usar to_date/to_timestamp com padrão."),
    _rule("FORMAT_PHRASE", r"\(\s*FORMAT\s+'", "manual",
          "Frase (FORMAT '...') passa sem conversão e é inválida no Databricks; usar "
          "date_format/format_number."),
    _rule("CASESPECIFIC", _L + r"(?:NOT\s+)?CASESPECIFIC" + _R + r"|\(\s*(?:NOT\s+)?CS\s*\)", "review",
          "Em modo TERA a comparação de texto ignora maiúsculas por padrão; no Databricks não. "
          "Revisar filtros/joins de texto (lower()/collation)."),
    _rule("ANY_LIST", r"=\s*ANY\s*\(", "manual",
          "SQLGlot converte x = ANY (a, b) em EXISTS((a, b), x -> x = x) — tautologia. "
          "Reescrever como IN (...)."),
    _rule("UPDATE_FROM", _L + r"UPDATE\s+[A-Za-z_][A-Za-z_0-9.]*(?:\s+[A-Za-z_]+)?\s+FROM" + _R,
          "manual", "UPDATE ... FROM do Teradata: reescrever como MERGE INTO."),
    _rule("DATE_ARITHMETIC",
          r"(?:CURRENT_DATE|DATE\s*'[^']*')\s*[-+]|[-+]\s*(?:CURRENT_DATE|DATE\s*'[^']*')",
          "review", "DATE - DATE retorna INTEGER (dias) no Teradata e INTERVAL no Spark; usar "
                    "datediff()/date_add() explicitamente."),
    _rule("TD_HASH_FUNCTIONS", _L + r"HASH(?:ROW|BUCKET|AMP|BAKAMP)\s*\(", "manual",
          "Funções de hash de distribuição não têm significado no Delta."),
    _rule("TD_STRING_FUNCTIONS", _L + r"(?:OREPLACE|OTRANSLATE|STRTOK|INDEX|CHARS|NVP)\s*\(",
          "manual", "Função específica do Teradata repassada sem tradução; mapear manualmente "
                    "(replace/translate/split_part/instr/length) e testar NULL/case."),
    _rule("ZEROIFNULL_NULLIFZERO", _L + r"(?:ZEROIFNULL|NULLIFZERO)\s*\(", "review",
          "Confirmar suporte no runtime alvo ou trocar por COALESCE(x, 0) / NULLIF(x, 0)."),
    _rule("LOCKING_ACCESS", _L + r"LOCKING\s+(?:ROW|TABLE|DATABASE|VIEW)?\s*[A-Za-z_0-9.]*\s*FOR\s+ACCESS"
          + _R, "review", "Leitura com lock ACCESS (leitura suja); Delta usa snapshot isolation: "
                          "remover o modificador."),
    _rule("BT_ET_TRANSACTION", r"^\s*(?:BT|ET|BEGIN\s+TRANSACTION|END\s+TRANSACTION)\s*;?\s*$",
          "manual", "Transação multi-statement: Delta só garante atomicidade por tabela; "
                    "redesenhar com staging + publicação."),
    _rule("NORMALIZE_EXPAND_PERIOD",
          _L + r"(?:NORMALIZE|EXPAND\s+ON|PERIOD\s*\(|P_INTERSECT|P_NORMALIZE)" + _R, "manual",
          "Semântica temporal do Teradata sem equivalente direto."),
    _rule("RECURSIVE_CTE", _L + r"WITH\s+RECURSIVE" + _R, "review",
          "Verificar suporte a CTE recursiva no runtime alvo."),
    _rule("IDENTITY_COLUMN", _L + r"GENERATED\s+(?:ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY" + _R,
          "review", "Identity do Delta não garante a mesma sequência/gaps da origem."),
)

SEVERITY_ORDER = {"info": 0, "review": 1, "manual": 2}
_INDEX_CLAUSE = re.compile(
    r"(?:(?:UNIQUE\s+)?PRIMARY|SECONDARY|JOIN|CREATE\s+(?:UNIQUE\s+)?)\s*INDEX\s*[A-Za-z_0-9]*\s*\(",
    re.I)


def detect(sql: str) -> list[Rule]:
    """Regras que casam com o SQL (comentários e literais removidos para evitar falso positivo)."""
    cleaned = strip_comments_and_strings(sql)
    # "PRIMARY INDEX (x)" não é a função INDEX(); remove cláusulas de índice antes dessa regra.
    without_index_clauses = _INDEX_CLAUSE.sub(" ", cleaned)
    found = [r for r in RULES if r.pattern.search(
        without_index_clauses if r.feature == "TD_STRING_FUNCTIONS" else cleaned)]
    names = {r.feature for r in found}
    if "UNIQUE_PRIMARY_INDEX" in names:
        found = [r for r in found if r.feature != "PRIMARY_INDEX"]
    if "TOP_WITH_TIES" in names:
        found = [r for r in found if r.feature != "TOP_N"]
    return found


def strip_comments_and_strings(sql: str) -> str:
    """Remove comentários e conteúdo de literais (mantém as aspas, para FORMAT 'x' casar)."""
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)
