"""Mapeamento determinístico de tipos Teradata -> Databricks (Delta), com severidade explícita.

Cada mapeamento declara se é seguro (``ok``), se exige revisão semântica (``review``) ou se
não há equivalente direto (``manual``). Nada é inventado: tipo desconhecido é ``manual``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class TypeMapping:
    source: str
    target: str | None
    severity: str          # ok | review | manual
    note: str = ""


_NUM = r"\s*\(\s*(\d+)\s*(?:,\s*(\d+)\s*)?\)"


def map_type(teradata_type: str) -> TypeMapping:
    raw = " ".join(teradata_type.strip().upper().split())
    simple = {
        "BYTEINT": ("TINYINT", "ok", ""),
        "SMALLINT": ("SMALLINT", "ok", ""),
        "INTEGER": ("INT", "ok", ""),
        "INT": ("INT", "ok", ""),
        "BIGINT": ("BIGINT", "ok", ""),
        "DATE": ("DATE", "ok", "Conferir DATEFORM/FORMAT da origem no unload"),
        "FLOAT": ("DOUBLE", "ok", ""),
        "REAL": ("DOUBLE", "ok", ""),
        "DOUBLE PRECISION": ("DOUBLE", "ok", ""),
        "CLOB": ("STRING", "ok", ""),
        "BLOB": ("BINARY", "ok", ""),
        "JSON": ("STRING", "review", "Avaliar VARIANT/STRUCT conforme o runtime alvo"),
        "XML": ("STRING", "review", "Sem tipo XML nativo; validar parsing a jusante"),
        "NUMBER": ("DECIMAL(38,10)", "review",
                   "NUMBER sem precisão é ponto flutuante decimal; escala 10 é escolha a validar"),
        "TIME": (None, "manual", "Databricks não tem TIME; decidir STRING ou segundos desde 0h"),
    }
    if raw in simple:
        target, severity, note = simple[raw]
        return TypeMapping(raw, target, severity, note)

    match = re.fullmatch(r"(DECIMAL|NUMERIC|NUMBER)" + _NUM, raw)
    if match:
        precision, scale = int(match.group(2)), int(match.group(3) or 0)
        if precision > 38:
            return TypeMapping(raw, None, "manual", "Precisão > 38 não cabe em DECIMAL do Spark")
        return TypeMapping(raw, f"DECIMAL({precision},{scale})", "ok")

    match = re.fullmatch(r"(VARCHAR|CHARACTER VARYING|CHAR|CHARACTER|VARGRAPHIC|GRAPHIC)"
                         r"\s*\(\s*(\d+)\s*\)", raw)
    if match:
        kind = match.group(1)
        if kind in ("CHAR", "CHARACTER"):
            return TypeMapping(raw, "STRING", "review",
                               "CHAR(n) faz padding com espaços no Teradata; STRING não. Comparações "
                               "e hashes mudam se a origem não for normalizada (rtrim).")
        if "GRAPHIC" in kind:
            return TypeMapping(raw, "STRING", "review", "Conferir charset (KANJI/UNICODE) no unload")
        return TypeMapping(raw, "STRING", "ok", "Comprimento não é imposto; usar CHECK se necessário")

    match = re.fullmatch(r"TIMESTAMP(?:\s*\(\s*(\d)\s*\))?( WITH TIME ZONE)?", raw)
    if match:
        if match.group(2):
            return TypeMapping(raw, "TIMESTAMP", "review",
                               "Spark TIMESTAMP é instante em UTC; normalizar o offset no unload")
        return TypeMapping(raw, "TIMESTAMP", "review" if match.group(1) not in (None, "0", "6")
                           else "ok", "Sem fuso: assumir UTC e documentar a premissa")

    if re.fullmatch(r"(VAR)?BYTE\s*\(\s*\d+\s*\)", raw):
        return TypeMapping(raw, "BINARY", "ok")
    if raw.startswith("PERIOD"):
        return TypeMapping(raw, None, "manual",
                           "PERIOD não existe no Delta: separar em colunas _begin/_end e revisar "
                           "predicados (OVERLAPS, CONTAINS, P_INTERSECT)")
    if raw.startswith("INTERVAL"):
        return TypeMapping(raw, None, "manual", "Revisar aritmética de INTERVAL caso a caso")
    return TypeMapping(raw, None, "manual", "Tipo sem mapeamento conhecido")
