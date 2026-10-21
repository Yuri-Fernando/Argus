"""Leitura de batches (manifesto + contrato), hashing canônico e semântica de CDC.

Semântica de consolidação (idêntica nos dois engines e na reconciliação):
- A ordem autoritativa é ``commit_seq`` (posição de commit na origem), nunca ``event_ts``.
  Duas mudanças com o mesmo timestamp são ordenadas corretamente; um update com timestamp
  "mais antigo" mas commit posterior vence, como no log da origem.
- O snapshot é consistente no ``source_watermark`` W: todas as suas linhas carregam
  ``commit_seq = W``. Eventos de CDC com ``commit_seq <= W`` já estão refletidos no snapshot e
  são registrados no Bronze, mas não aplicados na Silver (``covered_by_snapshot``).
- Delete vira tombstone (``deleted = true``) e preserva a sequência, então um update atrasado
  com sequência menor não ressuscita a linha; um re-insert com sequência maior ressuscita.
- ``event_id`` é a identidade do evento: repetição idêntica é idempotente; mesmo id com
  payload diferente é falha de integridade (fail closed, nada é escrito).
"""
from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .contracts import Contract, ContractError, DriftReport
from .extraction.manifest import Manifest, verify_manifest

NULL_TOKEN = "\\N"
SEPARATOR = "\x1f"


class IntegrityError(ValueError):
    """Colisão de event_id, sequência ambígua ou snapshot inconsistente — falha o batch."""


def canonical_hash(values: Iterable[str | None]) -> str:
    """sha256 sobre os valores canônicos; o engine Spark reproduz com sha2(concat_ws(...))."""
    joined = SEPARATOR.join(NULL_TOKEN if v is None else v for v in values)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def checksum_fragment(row_hash: str) -> int:
    """Parcela do checksum de tabela independente de ordem (soma dos 15 primeiros hex)."""
    return int(row_hash[:15], 16)


@dataclass(frozen=True)
class SourceEvent:
    row: dict[str, str | None]
    key: str
    seq: int
    event_id: str
    op: str
    source_file: str
    line: int

    def event_hash(self, contract: Contract) -> str:
        return canonical_hash(self.row[c] for c in contract.names)

    def target_row(self, contract: Contract) -> dict[str, str | None]:
        out = {c: self.row[c] for c in (contract.key, *contract.payload, contract.sequence,
                                        contract.event_id)}
        out["deleted"] = "true" if self.op == contract.delete_op else "false"
        return out


@dataclass(frozen=True)
class QuarantinedRow:
    batch_id: str
    source_file: str
    line: int
    event_id: str | None
    reasons: tuple[str, ...]
    raw: dict[str, str | None]


@dataclass
class LoadedBatch:
    manifest: Manifest
    events: list[SourceEvent] = field(default_factory=list)
    quarantined: list[QuarantinedRow] = field(default_factory=list)
    drift: DriftReport = field(default_factory=DriftReport)
    duplicate_rows: int = 0

    @property
    def batch_id(self) -> str:
        return self.manifest.batch_id


def load_batch(manifest_path: Path, contract: Contract) -> LoadedBatch:
    """Confere o manifesto, aplica o contrato linha a linha e valida integridade do batch."""
    manifest = verify_manifest(manifest_path)
    if manifest.stream != contract.name:
        raise ContractError(f"Manifesto do stream {manifest.stream!r} não casa com o contrato "
                            f"{contract.name!r}")
    batch = LoadedBatch(manifest=manifest)
    extra: set[str] = set()
    by_event_id: dict[str, SourceEvent] = {}
    fmt = manifest.format
    for entry, data_path in zip(manifest.files, manifest.data_paths):
        with data_path.open(newline="", encoding=fmt.encoding) as handle:
            reader = csv.DictReader(handle, delimiter=fmt.delimiter)
            drift = contract.check_header(reader.fieldnames or [])
            if drift.breaking:
                raise ContractError(f"Schema drift breaking em {entry.path}: faltam {list(drift.missing)}")
            extra.update(drift.extra)
            for line, raw in enumerate(reader, start=2):
                raw = {k: (None if v == fmt.null else v) for k, v in raw.items() if k is not None}
                row, violations = contract.validate(raw)
                if violations:
                    batch.quarantined.append(QuarantinedRow(
                        manifest.batch_id, entry.path, line, raw.get(contract.event_id),
                        tuple(str(v) for v in violations),
                        {k: raw.get(k) for k in contract.names}))
                    continue
                event = SourceEvent(row=row, key=str(row[contract.key]),
                                    seq=int(row[contract.sequence] or 0),
                                    event_id=str(row[contract.event_id]), op=str(row[contract.op]),
                                    source_file=entry.path, line=line)
                prior = by_event_id.get(event.event_id)
                if prior is not None:
                    if prior.event_hash(contract) != event.event_hash(contract):
                        raise IntegrityError(
                            f"event_id={event.event_id} repetido com payload diferente no batch "
                            f"{manifest.batch_id}")
                    batch.duplicate_rows += 1
                    continue
                by_event_id[event.event_id] = event
                batch.events.append(event)
    batch.drift = DriftReport(extra=tuple(sorted(extra)))
    _check_batch_integrity(batch, contract)
    batch.events.sort(key=lambda e: (e.seq, e.event_id))
    return batch


def _check_batch_integrity(batch: LoadedBatch, contract: Contract) -> None:
    manifest = batch.manifest
    if manifest.kind == "snapshot":
        bad = [e for e in batch.events
               if e.seq != manifest.source_watermark or e.op != "I"]
        if bad:
            raise IntegrityError(
                f"Snapshot inconsistente: {len(bad)} linha(s) fora do watermark "
                f"{manifest.source_watermark} ou com op != I")
        keys = [e.key for e in batch.events]
        if len(keys) != len(set(keys)):
            raise IntegrityError("Snapshot com chave duplicada")
        return
    seen: dict[tuple[str, int], str] = {}
    for event in batch.events:
        prior = seen.setdefault((event.key, event.seq), event.event_id)
        if prior != event.event_id:
            raise IntegrityError(f"Sequência ambígua: {contract.key}={event.key} tem dois eventos "
                                 f"com {contract.sequence}={event.seq}")


def missing_ranges(seqs: Iterable[int], start: int, end: int) -> list[tuple[int, int]]:
    """Intervalos fechados de sequências ausentes em [start, end] (sequência densa)."""
    present = sorted({s for s in seqs if start <= s <= end})
    gaps: list[tuple[int, int]] = []
    cursor = start
    for seq in present:
        if seq > cursor:
            gaps.append((cursor, seq - 1))
        cursor = seq + 1
    if cursor <= end:
        gaps.append((cursor, end))
    return gaps


def contiguous_high_watermark(checkpoint: int, seqs: Iterable[int]) -> int:
    """Maior sequência alcançável a partir do checkpoint sem buracos."""
    present = set(seqs)
    high = checkpoint
    while high + 1 in present:
        high += 1
    return high


def fold_state(batches: Iterable[LoadedBatch]) -> dict[str, SourceEvent]:
    """Estado final por chave (referência pura em Python usada pela reconciliação).

    Não lê nada do destino: parte só dos arquivos de origem já validados pelo contrato.
    """
    ordered = sorted(batches, key=lambda b: (b.manifest.kind != "snapshot", b.batch_id))
    state: dict[str, SourceEvent] = {}
    watermark: int | None = None
    for batch in ordered:
        if batch.manifest.kind == "snapshot":
            watermark = batch.manifest.source_watermark
            for event in batch.events:
                state[event.key] = event
            continue
        for event in batch.events:
            if watermark is not None and event.seq <= watermark:
                continue  # já refletido no snapshot
            current = state.get(event.key)
            if current is None or event.seq > current.seq:
                state[event.key] = event
    return state
