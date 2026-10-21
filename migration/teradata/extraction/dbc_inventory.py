"""Inventário somente-leitura do catálogo DBC do Teradata (nomes, tipos, PI, contagem de linhas).

Requer ``teradatasql`` e credenciais por variável de ambiente (TERADATA_HOST/USER/PASSWORD) —
nunca grave segredos no repositório. Não executado nesta base (sem Teradata disponível).
Não extrai linhas de dados; para carga volumétrica use TPT (extraction/tpt).
"""
from __future__ import annotations

import os
import re

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z_0-9$]*$")

COLUMNS_SQL = ("SELECT TableName, ColumnName, ColumnType, ColumnLength, DecimalTotalDigits, "
               "DecimalFractionalDigits, Nullable FROM DBC.ColumnsV WHERE DatabaseName = ? "
               "ORDER BY TableName, ColumnId")
OBJECTS_SQL = ("SELECT TableName, TableKind FROM DBC.TablesV WHERE DatabaseName = ? AND "
               "TableKind IN ('T','O','V','M','P','G') ORDER BY TableName")
INDEXES_SQL = ("SELECT TableName, IndexType, UniqueFlag, ColumnName FROM DBC.IndicesV WHERE "
               "DatabaseName = ? ORDER BY TableName, IndexNumber, ColumnPosition")
TABLE_KINDS = {"T": "TABLE", "O": "TABLE (NoPI)", "V": "VIEW", "M": "MACRO", "P": "PROCEDURE",
               "G": "TRIGGER"}


def inventory(database: str) -> dict[str, list[dict[str, object]]]:
    if not _IDENT.match(database):
        raise ValueError("database deve ser um identificador simples")
    try:
        import teradatasql
    except ImportError as exc:
        raise RuntimeError("Instale teradatasql (extra 'teradata') para usar o inventário") from exc
    host, user, password = (os.getenv(k) for k in ("TERADATA_HOST", "TERADATA_USER",
                                                   "TERADATA_PASSWORD"))
    if not all((host, user, password)):
        raise RuntimeError("Defina TERADATA_HOST, TERADATA_USER e TERADATA_PASSWORD no ambiente")
    with teradatasql.connect(host=host, user=user, password=password) as conn:
        with conn.cursor() as cur:
            out: dict[str, list[dict[str, object]]] = {}
            for key, sql in (("objects", OBJECTS_SQL), ("columns", COLUMNS_SQL),
                             ("indexes", INDEXES_SQL)):
                cur.execute(sql, (database,))
                names = [d[0] for d in cur.description]
                out[key] = [dict(zip(names, (v.strip() if isinstance(v, str) else v for v in row)))
                            for row in cur.fetchall()]
    for obj in out["objects"]:
        obj["Kind"] = TABLE_KINDS.get(str(obj["TableKind"]), str(obj["TableKind"]))
    return out
