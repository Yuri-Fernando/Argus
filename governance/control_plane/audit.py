"""Auditoria estruturada com correlation ID, redação de dados sensíveis e hash encadeado.

Cada evento carrega ``prev_hash`` e ``hash = sha256(prev_hash || json canônico do evento)``.
``verify()`` recalcula a cadeia e aponta o primeiro evento adulterado, removido ou reordenado.

Limites honestos: isso é *tamper-evident*, não *tamper-proof*. Quem controla o arquivo SQLite pode
reescrever a cadeia inteira; para detectar isso, guarde ``head()`` (hash da ponta) fora do banco
(ex.: no relatório consolidado, em um ticket ou em um repositório separado). Não afirmamos
imutabilidade.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from .clock import Clock, sequential_ids
from .store import ControlPlaneDB

GENESIS = "0" * 64
_SENSITIVE_KEYS = re.compile(
    r"(token|password|passwd|secret|api[_-]?key|authorization|credential|cpf|cnpj|document|"
    r"signature|sig)$", re.I)
_CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_LONG_SECRET = re.compile(r"\b(?:sbp_|ghp_|vcp_|sk-|whsec_|GOCSPX-)[A-Za-z0-9_-]{8,}")
REDACTED = "***REDACTED***"


def redact(value: Any) -> Any:
    """Remove segredos e dados pessoais brutos antes de qualquer gravação em log."""
    if isinstance(value, dict):
        return {k: (REDACTED if _SENSITIVE_KEYS.search(str(k)) else redact(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        text = _BEARER.sub(REDACTED, value)
        text = _LONG_SECRET.sub(REDACTED, text)
        text = _CPF.sub("***CPF***", text)
        return _EMAIL.sub("***EMAIL***", text)
    return value


@dataclass(frozen=True)
class AuditEvent:
    seq: int
    ts: str
    correlation_id: str
    actor: str
    action: str
    resource: str
    outcome: str
    detail: dict[str, Any]
    prev_hash: str
    hash: str


def _digest(prev_hash: str, record: dict[str, Any]) -> str:
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256((prev_hash + canonical).encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, db: ControlPlaneDB, clock: Clock | None = None,
                 id_factory: Callable[[], str] | None = None) -> None:
        self.db = db
        self.clock = clock or Clock()
        self._new_correlation = id_factory or sequential_ids("corr")

    def new_correlation_id(self) -> str:
        return self._new_correlation()

    def head(self) -> str:
        row = self.db.conn.execute("SELECT hash FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
        return row["hash"] if row else GENESIS

    def record(self, *, actor: str, action: str, resource: str, outcome: str,
               correlation_id: str | None = None, **detail: Any) -> AuditEvent:
        correlation_id = correlation_id or self.new_correlation_id()
        clean = redact(detail)
        ts = self.clock.now_iso()
        prev = self.head()
        record = {"ts": ts, "correlation_id": correlation_id, "actor": actor, "action": action,
                  "resource": resource, "outcome": outcome, "detail": clean}
        digest = _digest(prev, record)
        cur = self.db.conn.execute(
            "INSERT INTO audit_events (ts, correlation_id, actor, action, resource, outcome, "
            "detail_json, prev_hash, hash) VALUES (?,?,?,?,?,?,?,?,?)",
            (ts, correlation_id, actor, action, resource, outcome,
             json.dumps(clean, sort_keys=True, ensure_ascii=False), prev, digest))
        self.db.conn.commit()
        return AuditEvent(int(cur.lastrowid or 0), ts, correlation_id, actor, action, resource,
                          outcome, clean, prev, digest)

    def events(self, *, action: str | None = None, actor: str | None = None,
               outcome: str | None = None, resource: str | None = None) -> list[AuditEvent]:
        sql, args = "SELECT * FROM audit_events WHERE 1=1", []
        for column, value in (("action", action), ("actor", actor), ("outcome", outcome),
                              ("resource", resource)):
            if value is not None:
                sql += f" AND {column} = ?"
                args.append(value)
        rows = self.db.conn.execute(sql + " ORDER BY seq", args).fetchall()
        return [AuditEvent(r["seq"], r["ts"], r["correlation_id"], r["actor"], r["action"],
                           r["resource"], r["outcome"], json.loads(r["detail_json"]),
                           r["prev_hash"], r["hash"]) for r in rows]

    def verify(self) -> dict[str, Any]:
        """Recalcula a cadeia. ``ok=False`` aponta o primeiro ``seq`` inconsistente."""
        prev, count = GENESIS, 0
        for r in self.db.conn.execute("SELECT * FROM audit_events ORDER BY seq"):
            record = {"ts": r["ts"], "correlation_id": r["correlation_id"], "actor": r["actor"],
                      "action": r["action"], "resource": r["resource"], "outcome": r["outcome"],
                      "detail": json.loads(r["detail_json"])}
            if r["prev_hash"] != prev or _digest(prev, record) != r["hash"]:
                return {"ok": False, "events": count, "first_broken_seq": r["seq"], "head": self.head()}
            prev, count = r["hash"], count + 1
        return {"ok": True, "events": count, "first_broken_seq": None, "head": prev}
