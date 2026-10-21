"""Engine de referência em SQLite (zero dependências). NÃO é Databricks nem conector Teradata.

Serve para testar a semântica de migração offline. Cada batch é uma única transação SQLite
que cobre Bronze, Silver, quarentena, gaps, checkpoint e audit trail — ou tudo entra, ou nada.
O engine real Spark/Delta (``spark_engine.py``) reproduz a mesma semântica tabela a tabela.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..contracts import Contract
from ..extraction.manifest import manifest_digest
from ..model import (
    IntegrityError, LoadedBatch, canonical_hash, contiguous_high_watermark, load_batch,
    missing_ranges,
)


class GapDetectedError(RuntimeError):
    pass


class FaultInjected(RuntimeError):
    """Falha simulada no meio do batch (teste de retry/rollback)."""


@dataclass
class BatchResult:
    batch_id: str
    status: str
    new_events: int = 0
    duplicate_events: int = 0
    covered_by_snapshot: int = 0
    silver_changes: int = 0
    quarantined: int = 0
    gaps: list[list[int]] = field(default_factory=list)
    drift_extra_columns: list[str] = field(default_factory=list)
    checkpoint_before: int | None = None
    checkpoint_after: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _schema(contract: Contract) -> str:
    data_cols = ", ".join(f"{_q(c)} TEXT" for c in contract.names if c != contract.sequence)
    silver_cols = ", ".join(f"{_q(c)} TEXT" for c in contract.payload)
    key, seq = _q(contract.key), _q(contract.sequence)
    return f"""
    CREATE TABLE IF NOT EXISTS bronze (
        {data_cols}, {seq} INTEGER NOT NULL, event_hash TEXT NOT NULL, batch_id TEXT NOT NULL,
        source_file TEXT NOT NULL, source_line INTEGER NOT NULL, applied INTEGER NOT NULL,
        ingested_at TEXT NOT NULL, PRIMARY KEY ({_q(contract.event_id)}));
    CREATE INDEX IF NOT EXISTS bronze_seq ON bronze ({seq});
    CREATE TABLE IF NOT EXISTS silver (
        {key} TEXT PRIMARY KEY, {silver_cols}, {seq} INTEGER NOT NULL,
        {_q(contract.event_id)} TEXT NOT NULL, deleted TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS gold_staging (region TEXT, status TEXT, orders INTEGER,
        revenue TEXT, PRIMARY KEY (region, status));
    CREATE TABLE IF NOT EXISTS gold (region TEXT, status TEXT, orders INTEGER, revenue TEXT,
        PRIMARY KEY (region, status));
    CREATE TABLE IF NOT EXISTS gold_publications (version INTEGER PRIMARY KEY AUTOINCREMENT,
        published_at TEXT NOT NULL, silver_checksum TEXT NOT NULL, report TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS quarantine (batch_id TEXT, source_file TEXT, source_line INTEGER,
        event_id TEXT, commit_seq INTEGER, reasons TEXT, raw TEXT, resolved_by_batch TEXT,
        PRIMARY KEY (batch_id, source_file, source_line));
    CREATE TABLE IF NOT EXISTS batches (batch_id TEXT PRIMARY KEY, manifest_sha256 TEXT NOT NULL,
        kind TEXT NOT NULL, status TEXT NOT NULL, result TEXT NOT NULL, started_at TEXT,
        finished_at TEXT);
    CREATE TABLE IF NOT EXISTS checkpoints (stream TEXT PRIMARY KEY, snapshot_watermark INTEGER,
        high_watermark INTEGER, last_batch TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS cdc_gaps (stream TEXT, gap_start INTEGER, gap_end INTEGER,
        detected_batch TEXT, resolved_batch TEXT, PRIMARY KEY (stream, gap_start, gap_end));
    CREATE TABLE IF NOT EXISTS schema_drift (batch_id TEXT, column_name TEXT, kind TEXT,
        PRIMARY KEY (batch_id, column_name));
    CREATE TABLE IF NOT EXISTS audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
        batch_id TEXT, action TEXT NOT NULL, detail TEXT NOT NULL);
    """


def connect(database: Path, contract: Contract) -> sqlite3.Connection:
    database.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(database, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(_schema(contract))
    return conn


def _audit(conn: sqlite3.Connection, batch: str | None, action: str, **detail: Any) -> None:
    conn.execute("INSERT INTO audit_log (ts, batch_id, action, detail) VALUES (?,?,?,?)",
                 (_now(), batch, action, json.dumps(detail, ensure_ascii=False, default=str)))


def apply_batch(database: Path, manifest_path: Path, contract: Contract, *,
                gap_policy: str | None = None, fail_after_events: int | None = None
                ) -> BatchResult:
    """Valida e aplica um batch de forma atômica e idempotente."""
    gap_policy = gap_policy or contract.extras.get("gap_policy", "fail")
    batch = load_batch(manifest_path, contract)  # falha antes de abrir transação
    digest = manifest_digest(manifest_path)
    with closing(connect(database, contract)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            result = _apply(conn, batch, digest, contract, gap_policy, fail_after_events)
        except Exception as exc:
            conn.execute("ROLLBACK")
            with conn:
                _audit(conn, batch.batch_id, "batch_failed", error=f"{type(exc).__name__}: {exc}")
            raise
        conn.execute("COMMIT")
        return result


def _apply(conn: sqlite3.Connection, batch: LoadedBatch, digest: str, contract: Contract,
           gap_policy: str, fail_after_events: int | None) -> BatchResult:
    manifest = batch.manifest
    started = _now()
    prior = conn.execute("SELECT manifest_sha256, result FROM batches WHERE batch_id=?",
                         (batch.batch_id,)).fetchone()
    if prior is not None:
        if prior["manifest_sha256"] != digest:
            raise IntegrityError(f"batch_id {batch.batch_id} reutilizado com manifesto diferente")
        _audit(conn, batch.batch_id, "batch_replay_skipped", manifest_sha256=digest)
        return BatchResult(batch_id=batch.batch_id, status="replay_skipped")

    ckpt = conn.execute("SELECT * FROM checkpoints WHERE stream=?", (contract.name,)).fetchone()
    if manifest.kind == "snapshot":
        if ckpt is not None:
            raise IntegrityError("Snapshot já carregado para este stream; re-baseline exige "
                                 "um destino novo")
        watermark = high = int(manifest.source_watermark or 0)
    else:
        if ckpt is None:
            raise IntegrityError("Batch de CDC recebido antes do snapshot inicial")
        watermark, high = int(ckpt["snapshot_watermark"]), int(ckpt["high_watermark"])
    result = BatchResult(batch_id=batch.batch_id, status="committed", checkpoint_before=high,
                         duplicate_events=batch.duplicate_rows,
                         drift_extra_columns=list(batch.drift.extra))

    # Gaps: sequências entregues (válidas ou em quarentena) acima do checkpoint.
    new_seqs = {e.seq for e in batch.events if e.seq > high}
    quarantined_seqs = {_seq_or_none(q.raw.get(contract.sequence)) for q in batch.quarantined}
    quarantined_seqs.discard(None)
    known = {r[0] for r in conn.execute(
        f"SELECT {_q(contract.sequence)} FROM bronze WHERE {_q(contract.sequence)} > ?", (high,))}
    known |= {r[0] for r in conn.execute(
        "SELECT commit_seq FROM quarantine WHERE commit_seq > ?", (high,))}
    delivered = new_seqs | {s for s in quarantined_seqs if s is not None and s > high} | known
    if manifest.kind == "cdc" and delivered:
        gaps = missing_ranges(delivered, high + 1, max(delivered))
        if gaps:
            result.gaps = [list(g) for g in gaps]
            if gap_policy == "fail":
                raise GapDetectedError(f"Gap de CDC no batch {batch.batch_id}: {gaps} "
                                       f"(checkpoint={high})")
            for start, end in gaps:
                conn.execute("INSERT OR IGNORE INTO cdc_gaps VALUES (?,?,?,?,NULL)",
                             (contract.name, start, end, batch.batch_id))

    seq_col, eid = _q(contract.sequence), _q(contract.event_id)
    bronze_cols = [c for c in contract.names if c != contract.sequence]
    insert_bronze = (
        f"INSERT INTO bronze ({', '.join(_q(c) for c in bronze_cols)}, {seq_col}, event_hash, "
        f"batch_id, source_file, source_line, applied, ingested_at) "
        f"VALUES ({', '.join('?' for _ in bronze_cols)}, ?, ?, ?, ?, ?, ?, ?)")
    silver_cols = [contract.key, *contract.payload, contract.sequence, contract.event_id, "deleted"]
    upsert_silver = (
        f"INSERT INTO silver ({', '.join(_q(c) for c in silver_cols)}) "
        f"VALUES ({', '.join('?' for _ in silver_cols)}) "
        f"ON CONFLICT ({_q(contract.key)}) DO UPDATE SET "
        + ", ".join(f"{_q(c)}=excluded.{_q(c)}" for c in silver_cols[1:])
        + f" WHERE excluded.{seq_col} > silver.{seq_col}")

    for index, event in enumerate(batch.events):
        if fail_after_events is not None and index >= fail_after_events:
            raise FaultInjected(f"falha injetada após {fail_after_events} eventos")
        event_hash = event.event_hash(contract)
        existing = conn.execute(f"SELECT event_hash FROM bronze WHERE {eid}=?",
                                (event.event_id,)).fetchone()
        if existing is not None:
            if existing[0] != event_hash:
                raise IntegrityError(f"event_id={event.event_id} já existe no Bronze com payload "
                                     "diferente")
            result.duplicate_events += 1
            continue
        if manifest.kind == "cdc" and event.seq > watermark:
            clash = conn.execute(f"SELECT {eid} FROM bronze WHERE {seq_col}=?",
                                 (event.seq,)).fetchone()
            if clash is not None:
                raise IntegrityError(f"{contract.sequence}={event.seq} já pertence ao evento "
                                     f"{clash[0]}; sequência deveria ser única")
        covered = manifest.kind == "cdc" and event.seq <= watermark
        conn.execute(insert_bronze, (*[event.row[c] for c in bronze_cols], event.seq, event_hash,
                                     batch.batch_id, event.source_file, event.line,
                                     0 if covered else 1, _now()))
        result.new_events += 1
        if covered:
            result.covered_by_snapshot += 1
            continue
        target = event.target_row(contract)
        conn.execute(upsert_silver, [target[c] for c in silver_cols])
        result.silver_changes += conn.execute("SELECT changes()").fetchone()[0]

    for q in batch.quarantined:
        conn.execute("INSERT OR REPLACE INTO quarantine VALUES (?,?,?,?,?,?,?,NULL)",
                     (q.batch_id, q.source_file, q.line, q.event_id,
                      _seq_or_none(q.raw.get(contract.sequence)), json.dumps(list(q.reasons),
                      ensure_ascii=False), json.dumps(q.raw, ensure_ascii=False)))
    result.quarantined = len(batch.quarantined)
    conn.execute(f"UPDATE quarantine SET resolved_by_batch=? WHERE resolved_by_batch IS NULL AND "
                 f"event_id IN (SELECT {eid} FROM bronze)", (batch.batch_id,))
    for column in batch.drift.extra:
        conn.execute("INSERT OR IGNORE INTO schema_drift VALUES (?,?,'additive_ignored')",
                     (batch.batch_id, column))

    delivered_now = {r[0] for r in conn.execute(
        f"SELECT {seq_col} FROM bronze WHERE {seq_col} > ?", (high,))}
    delivered_now |= {r[0] for r in conn.execute(
        "SELECT commit_seq FROM quarantine WHERE commit_seq > ?", (high,))}
    new_high = contiguous_high_watermark(high, delivered_now)
    for gap in conn.execute("SELECT gap_start, gap_end FROM cdc_gaps WHERE stream=? AND "
                            "resolved_batch IS NULL", (contract.name,)).fetchall():
        if gap[1] <= new_high:
            conn.execute("UPDATE cdc_gaps SET resolved_batch=? WHERE stream=? AND gap_start=? "
                         "AND gap_end=?", (batch.batch_id, contract.name, gap[0], gap[1]))
    conn.execute("INSERT OR REPLACE INTO checkpoints VALUES (?,?,?,?,?)",
                 (contract.name, watermark, new_high, batch.batch_id, _now()))
    result.checkpoint_after = new_high
    conn.execute("INSERT INTO batches VALUES (?,?,?,?,?,?,?)",
                 (batch.batch_id, digest, manifest.kind, result.status,
                  json.dumps(result.as_dict()), started, _now()))
    _audit(conn, batch.batch_id, "batch_committed", **result.as_dict())
    return result


def _seq_or_none(value: str | None) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except ValueError:
        return None


# --------------------------------------------------------------------------- leitura / Gold


def read_silver(database: Path, contract: Contract) -> dict[str, dict[str, str | None]]:
    with closing(connect(database, contract)) as conn:
        rows = conn.execute("SELECT * FROM silver").fetchall()
    cols = contract.target_columns
    return {str(r[contract.key]): {c: (None if r[c] is None else str(r[c])) for c in cols}
            for r in rows}


def read_gold(database: Path, contract: Contract, table: str = "gold") -> dict[tuple[str, str], tuple[int, str]]:
    if table not in ("gold", "gold_staging"):
        raise ValueError(table)
    with closing(connect(database, contract)) as conn:
        return {(r["region"], r["status"]): (int(r["orders"]), r["revenue"])
                for r in conn.execute(f"SELECT * FROM {table}")}


def build_gold_staging(database: Path, contract: Contract) -> None:
    """Agrega a Silver em gold_staging (ainda não visível para consumidores)."""
    groups: dict[tuple[str, str], tuple[int, Decimal]] = {}
    with closing(connect(database, contract)) as conn:
        for row in conn.execute("SELECT region, status, amount FROM silver WHERE deleted='false'"):
            count, total = groups.get((row[0], row[1]), (0, Decimal("0")))
            groups[(row[0], row[1])] = (count + 1, total + Decimal(row[2]))
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM gold_staging")
            conn.executemany("INSERT INTO gold_staging VALUES (?,?,?,?)",
                             [(r, s, n, f"{t:.2f}") for (r, s), (n, t) in sorted(groups.items())])


def publish_gold(database: Path, contract: Contract, report: dict[str, Any]) -> int:
    """Promove gold_staging -> gold numa transação, só chamado após o gate PASS."""
    checksum = str(report.get("target", {}).get("checksum"))
    with closing(connect(database, contract)) as conn:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            last = conn.execute("SELECT version, silver_checksum FROM gold_publications ORDER BY "
                                "version DESC LIMIT 1").fetchone()
            unchanged = conn.execute(
                "SELECT COUNT(*) FROM (SELECT * FROM (SELECT * FROM gold EXCEPT SELECT * FROM "
                "gold_staging) UNION ALL SELECT * FROM (SELECT * FROM gold_staging EXCEPT "
                "SELECT * FROM gold))").fetchone()[0] == 0
            if last is not None and last["silver_checksum"] == checksum and unchanged:
                _audit(conn, None, "gold_publication_unchanged", version=last["version"])
                return int(last["version"])
            conn.execute("DELETE FROM gold")
            conn.execute("INSERT INTO gold SELECT * FROM gold_staging")
            cur = conn.execute("INSERT INTO gold_publications (published_at, silver_checksum, "
                               "report) VALUES (?,?,?)",
                               (_now(), checksum, json.dumps(report, ensure_ascii=False,
                                                             default=str)))
            _audit(conn, None, "gold_published", version=cur.lastrowid)
            return int(cur.lastrowid or 0)


def record_gate_failure(database: Path, contract: Contract, report: dict[str, Any]) -> None:
    with closing(connect(database, contract)) as conn:
        with conn:
            _audit(conn, None, "gold_publication_blocked", reasons=report.get("gate_reasons", []))


def operational_state(database: Path, contract: Contract) -> dict[str, Any]:
    with closing(connect(database, contract)) as conn:
        ckpt = conn.execute("SELECT * FROM checkpoints WHERE stream=?", (contract.name,)).fetchone()
        return {
            "checkpoint": dict(ckpt) if ckpt else None,
            "open_gaps": [dict(r) for r in conn.execute(
                "SELECT gap_start, gap_end, detected_batch FROM cdc_gaps WHERE resolved_batch "
                "IS NULL")],
            "resolved_gaps": [dict(r) for r in conn.execute(
                "SELECT gap_start, gap_end, detected_batch, resolved_batch FROM cdc_gaps WHERE "
                "resolved_batch IS NOT NULL")],
            "open_quarantine": [dict(r) for r in conn.execute(
                "SELECT batch_id, event_id, commit_seq, reasons FROM quarantine WHERE "
                "resolved_by_batch IS NULL")],
            "quarantine_total": conn.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0],
            "schema_drift": [dict(r) for r in conn.execute("SELECT * FROM schema_drift")],
            "bronze_events": conn.execute("SELECT COUNT(*) FROM bronze").fetchone()[0],
            "batches": [r[0] for r in conn.execute("SELECT batch_id FROM batches ORDER BY batch_id")],
            "gold_publications": conn.execute("SELECT COUNT(*) FROM gold_publications").fetchone()[0],
            "audit_events": conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0],
        }


def rebuild_silver_from_bronze(database: Path, contract: Contract) -> dict[str, str]:
    """Replay a partir do ledger Bronze: recompõe a Silver e devolve o hash de estado antes/depois.

    Prova que a Silver é função determinística do Bronze (útil após incidente ou correção).
    """
    before = state_hash(read_silver(database, contract), contract)
    with closing(connect(database, contract)) as conn:
        ckpt = conn.execute("SELECT snapshot_watermark FROM checkpoints").fetchone()
        if ckpt is None:
            raise IntegrityError("Nada para reconstruir: stream sem snapshot")
        silver_cols = [contract.key, *contract.payload, contract.sequence, contract.event_id]
        rows = conn.execute(
            f"SELECT {', '.join(_q(c) for c in silver_cols)}, {_q(contract.op)} FROM bronze "
            f"WHERE applied=1 ORDER BY {_q(contract.sequence)}, {_q(contract.event_id)}").fetchall()
        state: dict[str, tuple[Any, ...]] = {}
        for row in rows:
            values = tuple(row[c] for c in silver_cols)
            deleted = "true" if row[contract.op] == contract.delete_op else "false"
            state[str(row[contract.key])] = (*values, deleted)
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM silver")
            conn.executemany(
                f"INSERT INTO silver ({', '.join(_q(c) for c in contract.target_columns)}) "
                f"VALUES ({', '.join('?' for _ in contract.target_columns)})", list(state.values()))
            _audit(conn, None, "silver_rebuilt_from_bronze", rows=len(state))
    after = state_hash(read_silver(database, contract), contract)
    return {"before": before, "after": after}


def state_hash(rows: dict[str, dict[str, str | None]], contract: Contract) -> str:
    return canonical_hash(canonical_hash(rows[k][c] for c in contract.target_columns)
                          for k in sorted(rows))


class SqliteEngine:
    """Adaptador do engine de referência para o DAG local (mesma interface do SparkEngine)."""

    name = "sqlite"

    def __init__(self, workdir: Path, contract: Contract) -> None:
        self.database = workdir / "argus_migration.sqlite3"
        self.contract = contract

    def apply_batch(self, manifest: Path, **kwargs: Any) -> dict[str, Any]:
        return apply_batch(self.database, manifest, self.contract, **kwargs).as_dict()

    def build_gold_staging(self) -> None:
        build_gold_staging(self.database, self.contract)

    def read_silver(self) -> dict[str, dict[str, str | None]]:
        return read_silver(self.database, self.contract)

    def read_gold(self, staging: bool = False) -> dict[tuple[str, str], tuple[int, str]]:
        return read_gold(self.database, self.contract, "gold_staging" if staging else "gold")

    def operational_state(self) -> dict[str, Any]:
        return operational_state(self.database, self.contract)

    def publish_gold(self, report: dict[str, Any]) -> int:
        return publish_gold(self.database, self.contract, report)

    def record_gate_failure(self, report: dict[str, Any]) -> None:
        record_gate_failure(self.database, self.contract, report)

    def close(self) -> None:
        pass
