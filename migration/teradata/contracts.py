"""Contrato de dados tipado do feed Teradata -> Bronze (DECIMAL/TIMESTAMP/NULL, drift, quarentena).

O contrato é a única fonte da verdade do schema: o engine SQLite de referência, o engine
Spark/Delta e a reconciliação leem os tipos daqui. Cada valor aceito é normalizado para uma
forma canônica em texto — a mesma que o Spark produz com ``CAST(col AS STRING)`` sob
``spark.sql.session.timeZone=UTC`` — para que hashes por chave sejam comparáveis entre engines.

Regras deliberadamente estritas (nada de arredondamento ou truncamento silencioso):
- DECIMAL(p,s): escala maior que ``s`` é violação, não arredondamento.
- TIMESTAMP(0): aceita ``YYYY-MM-DD HH:MM:SS`` ou ``YYYY-MM-DDTHH:MM:SS``; tratado como UTC
  (TIMESTAMP do Teradata não carrega fuso — a premissa precisa ser confirmada na origem).
- CHAR(n): espaços à direita são removidos (Teradata faz padding de CHAR; STRING no Delta não).
- Campo vazio no unload = NULL; o contrato decide se NULL é permitido.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

_TYPE_RE = re.compile(
    r"^(?P<base>VARCHAR|CHAR|DECIMAL|TIMESTAMP|DATE|INTEGER|BIGINT|SMALLINT|BYTEINT)"
    r"(?:\((?P<a>\d+)(?:\s*,\s*(?P<b>\d+))?\))?$"
)
# Formatos aceitos — os mesmos padrões são usados como `rlike` no engine Spark.
DECIMAL_PATTERN = r"^(-?)([0-9]+)(?:\.([0-9]+))?$"
TIMESTAMP_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}$"
DATE_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
INTEGER_PATTERN = r"^-?[0-9]+$"
DECIMAL_RE, TIMESTAMP_RE = re.compile(DECIMAL_PATTERN), re.compile(TIMESTAMP_PATTERN)
DATE_RE, INTEGER_RE = re.compile(DATE_PATTERN), re.compile(INTEGER_PATTERN)
_INT_RANGES = {
    "BYTEINT": (-(2**7), 2**7 - 1),
    "SMALLINT": (-(2**15), 2**15 - 1),
    "INTEGER": (-(2**31), 2**31 - 1),
    "BIGINT": (-(2**63), 2**63 - 1),
}
# Tipo Spark/Delta equivalente usado pelo engine Spark e pelo gerador de DDL.
SPARK_TYPES = {
    "VARCHAR": "STRING", "CHAR": "STRING", "TIMESTAMP": "TIMESTAMP", "DATE": "DATE",
    "BYTEINT": "TINYINT", "SMALLINT": "SMALLINT", "INTEGER": "INT", "BIGINT": "BIGINT",
}


class ContractError(ValueError):
    """Violação estrutural (drift breaking, contrato inválido) — falha o batch inteiro."""


@dataclass(frozen=True)
class ColumnType:
    base: str
    length: int | None = None
    precision: int | None = None
    scale: int | None = None

    @classmethod
    def parse(cls, text: str) -> "ColumnType":
        match = _TYPE_RE.match(text.strip().upper().replace(" ", ""))
        if not match:
            raise ContractError(f"Tipo não suportado pelo contrato: {text!r}")
        base, a, b = match["base"], match["a"], match["b"]
        if base == "DECIMAL":
            if a is None:
                raise ContractError("DECIMAL exige precisão explícita, ex.: DECIMAL(18,2)")
            return cls(base, precision=int(a), scale=int(b or 0))
        if base in ("VARCHAR", "CHAR"):
            return cls(base, length=int(a or 1))
        if base == "TIMESTAMP" and a not in (None, "0"):
            raise ContractError("Somente TIMESTAMP(0) é suportado nesta versão do contrato")
        return cls(base)

    @property
    def spark_type(self) -> str:
        if self.base == "DECIMAL":
            return f"DECIMAL({self.precision},{self.scale})"
        return SPARK_TYPES[self.base]

    def normalize(self, raw: str) -> str:
        """Converte o texto bruto para a forma canônica ou levanta ValueError."""
        if self.base in ("VARCHAR", "CHAR"):
            value = raw.rstrip(" ") if self.base == "CHAR" else raw
            if len(value) > (self.length or 0):
                raise ValueError(f"excede {self.base}({self.length})")
            return value
        text = raw.strip()
        if self.base == "DECIMAL":
            match = DECIMAL_RE.match(text)
            if not match:
                raise ValueError("DECIMAL inválido")
            integer_part, fraction = match.group(2), match.group(3) or ""
            if len(fraction) > (self.scale or 0):
                raise ValueError(f"escala maior que {self.scale} (arredondamento não é silencioso)")
            if len(integer_part.lstrip("0")) > (self.precision or 0) - (self.scale or 0):
                raise ValueError(f"excede DECIMAL({self.precision},{self.scale})")
            try:
                return f"{Decimal(text):.{self.scale}f}"
            except InvalidOperation as exc:  # pragma: no cover - regex já garante o formato
                raise ValueError("DECIMAL inválido") from exc
        if self.base == "TIMESTAMP":
            if not TIMESTAMP_RE.match(text):
                raise ValueError("TIMESTAMP(0) inválido")
            try:
                parsed = datetime.strptime(text.replace("T", " "), "%Y-%m-%d %H:%M:%S")
            except ValueError as exc:
                raise ValueError("TIMESTAMP(0) inválido") from exc
            return parsed.strftime("%Y-%m-%d %H:%M:%S")
        if self.base == "DATE":
            try:
                if not DATE_RE.match(text):
                    raise ValueError
                return datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d")
            except ValueError as exc:
                raise ValueError("DATE inválido") from exc
        low, high = _INT_RANGES[self.base]
        if not INTEGER_RE.match(text):
            raise ValueError(f"{self.base} inválido")
        integer = int(text)
        if not low <= integer <= high:
            raise ValueError(f"fora do intervalo de {self.base}")
        return str(integer)


@dataclass(frozen=True)
class Column:
    name: str
    type: ColumnType
    nullable: bool = True
    delete_may_be_null: bool = False
    allowed: tuple[str, ...] | None = None
    min_value: Decimal | None = None
    pii: str | None = None


@dataclass(frozen=True)
class Violation:
    column: str
    reason: str

    def __str__(self) -> str:
        return f"{self.column}: {self.reason}"


@dataclass(frozen=True)
class DriftReport:
    missing: tuple[str, ...] = ()
    extra: tuple[str, ...] = ()

    @property
    def breaking(self) -> bool:
        return bool(self.missing)

    def as_dict(self) -> dict[str, Any]:
        return {"missing": list(self.missing), "extra": list(self.extra), "breaking": self.breaking}


@dataclass(frozen=True)
class Contract:
    name: str
    version: int
    key: str
    sequence: str
    event_id: str
    op: str
    columns: tuple[Column, ...]
    source: str = ""
    delete_op: str = "D"
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.columns)

    @property
    def payload(self) -> tuple[str, ...]:
        """Colunas de negócio além de chave e metadados de CDC."""
        meta = {self.key, self.sequence, self.event_id, self.op}
        return tuple(c.name for c in self.columns if c.name not in meta)

    @property
    def target_columns(self) -> tuple[str, ...]:
        """Schema da Silver: chave, payload, sequência, event_id e flag de tombstone."""
        return (self.key, *self.payload, self.sequence, self.event_id, "deleted")

    def column(self, name: str) -> Column:
        for col in self.columns:
            if col.name == name:
                return col
        raise KeyError(name)

    def check_header(self, header: list[str] | tuple[str, ...]) -> DriftReport:
        present = {h.strip() for h in header}
        expected = set(self.names)
        return DriftReport(missing=tuple(sorted(expected - present)),
                           extra=tuple(sorted(present - expected)))

    def validate(self, raw: dict[str, str | None]) -> tuple[dict[str, str | None], list[Violation]]:
        """Normaliza uma linha bruta. Devolve (linha canônica, violações)."""
        out: dict[str, str | None] = {}
        violations: list[Violation] = []
        op_raw = (raw.get(self.op) or "").strip()
        is_delete = op_raw == self.delete_op
        for col in self.columns:
            text = raw.get(col.name)
            if text is None or text.strip() == "":
                out[col.name] = None
                if not col.nullable and not (is_delete and col.delete_may_be_null):
                    violations.append(Violation(col.name, "NULL não permitido"))
                continue
            try:
                value = col.type.normalize(text)
            except ValueError as exc:
                out[col.name] = None
                violations.append(Violation(col.name, str(exc)))
                continue
            if col.allowed is not None and value not in col.allowed:
                violations.append(Violation(col.name, f"valor fora do domínio {list(col.allowed)}"))
            if col.min_value is not None and Decimal(value) < col.min_value:
                violations.append(Violation(col.name, f"menor que o mínimo {col.min_value}"))
            out[col.name] = value
        return out, violations


def contract_from_dict(spec: dict[str, Any]) -> Contract:
    try:
        columns = tuple(
            Column(
                name=c["name"],
                type=ColumnType.parse(c["type"]),
                nullable=bool(c.get("nullable", True)),
                delete_may_be_null=bool(c.get("delete_may_be_null", False)),
                allowed=tuple(str(v) for v in c["allowed"]) if c.get("allowed") else None,
                min_value=Decimal(str(c["min"])) if c.get("min") is not None else None,
                pii=c.get("pii"),
            )
            for c in spec["columns"]
        )
        contract = Contract(
            name=spec["name"], version=int(spec["version"]), key=spec["key"],
            sequence=spec["sequence"], event_id=spec["event_id"], op=spec["op"],
            columns=columns, source=spec.get("source", ""),
            delete_op=spec.get("delete_op", "D"),
            extras={k: v for k, v in spec.items() if k not in {
                "name", "version", "key", "sequence", "event_id", "op", "columns", "source",
                "delete_op"}},
        )
    except KeyError as exc:
        raise ContractError(f"Contrato incompleto: falta {exc}") from exc
    for required in (contract.key, contract.sequence, contract.event_id, contract.op):
        if required not in contract.names:
            raise ContractError(f"Coluna obrigatória {required!r} não declarada no contrato")
    if contract.column(contract.sequence).type.base not in _INT_RANGES:
        raise ContractError("A coluna de sequência precisa ser inteira (posição de commit/LSN)")
    return contract


def load_contract(path: Path | str) -> Contract:
    return contract_from_dict(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


DEFAULT_CONTRACT = Path(__file__).parent / "fixtures" / "contracts" / "orders.yaml"
