"""Gera unloads determinísticos que simulam o Teradata: snapshot particionado + batches de CDC.

Nada aqui vem de um Teradata real. Os dados são sintéticos (e-mails no domínio reservado
``example.test``) e servem para exercitar a semântica de migração, não para medir throughput.

Cenários:
- ``clean``: snapshot em W=1000 + 2 batches de CDC contíguos (update, delete, insert, dois
  updates com o mesmo event_ts, update com event_ts antigo mas commit posterior, evento
  anterior ao snapshot, replay idêntico no mesmo batch, re-insert após delete, update e
  delete da mesma chave).
- ``late``: igual ao clean, mas o commit 1009 chega atrasado no batch 3 — depois do delete
  1010 da mesma chave. Exige ``gap_policy=record``.
- ``dirty``: clean + batch 3 com coluna extra (drift aditivo) e duas linhas que violam o
  contrato (escala de DECIMAL e domínio de status) + batch 4 que remedia as duas.
"""
from __future__ import annotations

import csv
import zlib
from pathlib import Path

from .contracts import Contract
from .extraction.manifest import write_manifest

WATERMARK = 1000
SCENARIOS = ("clean", "late", "dirty")
_REGIONS = ("SP", "RJ", "MG")


def _snapshot_row(n: int) -> dict[str, str]:
    return {
        "order_id": str(n), "customer_id": f"C{n:06d}",
        "customer_email": f"cliente{n}@example.test", "region": _REGIONS[n % 3],
        "amount": f"{(n * 7) % 181 + 20}.50", "status": "PENDING" if n % 2 else "PAID",
        "event_ts": "2026-10-01 12:00:00", "commit_seq": str(WATERMARK),
        "event_id": f"SNAP-{n:09d}", "op": "I",
    }


def _change(base: dict[str, str], seq: int, ts: str, op: str, **values: str) -> dict[str, str]:
    row = {**base, **values, "commit_seq": str(seq), "event_id": f"CDC-{seq:010d}",
           "event_ts": ts, "op": op}
    if op == "D":
        for column in ("customer_id", "customer_email", "region", "amount", "status"):
            row[column] = ""
    return row


def _write_csv(path: Path, header: list[str], rows: list[dict[str, str]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return path


def generate(destination: Path, contract: Contract, *, rows: int = 12, scenario: str = "clean",
             partitions: int = 2, bulk_updates: int = 0) -> list[Path]:
    """Escreve os arquivos + manifestos e devolve os manifestos em ordem de ingestão."""
    if rows < 10:
        raise ValueError("rows deve ser >= 10 (o cenário usa as chaves 1..8)")
    if scenario not in SCENARIOS:
        raise ValueError(f"cenário desconhecido: {scenario}")
    header = list(contract.names)
    snap = {n: _snapshot_row(n) for n in range(1, rows + 1)}

    snapshot_dir = destination / "snapshot"
    buckets: dict[int, list[dict[str, str]]] = {p: [] for p in range(partitions)}
    for n, row in snap.items():
        # Particionamento da extração por hash da chave (equivalente ao HASHBUCKET do TPT).
        buckets[zlib.crc32(row["order_id"].encode()) % partitions].append(row)
    files = [_write_csv(snapshot_dir / f"part-{p:05d}.csv", header, buckets[p]) for p in buckets]
    manifests = [write_manifest(snapshot_dir, stream=contract.name, batch_id="0000-snapshot",
                                kind="snapshot", files=files, source_watermark=WATERMARK,
                                partition=f"hash(order_id) % {partitions}")]

    new_key = str(rows + 1)
    new_order = {"order_id": new_key, "customer_id": "CNEW000001",
                 "customer_email": "novo@example.test", "region": "SP", "status": "PAID"}
    batch1 = [
        _change(snap[1], 1001, "2026-10-02 09:00:00", "U", amount="999.95", status="PAID"),
        _change(snap[2], 1002, "2026-10-02 09:01:00", "D"),
        _change(new_order, 1003, "2026-10-02 09:02:00", "I", amount="123.40"),
        _change(snap[3], 1004, "2026-10-02 09:05:00", "U", status="SHIPPED"),
        _change(snap[3], 1005, "2026-10-02 09:05:00", "U", status="CANCELLED"),
        _change(snap[4], 1006, "2026-09-30 08:00:00", "U", amount="1.00"),
        _change(snap[5], 1007, "2026-10-02 09:07:00", "U", status="PAID"),
        _change(snap[6], 998, "2026-09-30 23:59:00", "U", amount="5.00"),
    ]
    batch1.append(dict(batch1[0]))  # replay idêntico dentro do mesmo micro-batch
    seq = 1007
    for i in range(bulk_updates):
        seq += 1
        n = (i * 7919) % rows + 1
        batch1.append(_change(snap[n], seq, "2026-10-02 10:00:00", "U",
                              amount=f"{(i * 13) % 997 + 1}.25", status="SHIPPED"))
    offset = seq - 1007

    def s(value: int) -> int:
        return value + offset

    batch2 = [
        _change(snap[2], s(1008), "2026-10-03 08:00:00", "I", amount="50.00", status="PENDING",
                customer_id=snap[2]["customer_id"], customer_email=snap[2]["customer_email"],
                region=snap[2]["region"]),
        _change(snap[7], s(1009), "2026-10-03 08:01:00", "U", amount="77.70"),
        _change(snap[7], s(1010), "2026-10-03 08:02:00", "D"),
    ]
    batches: list[tuple[str, list[dict[str, str]], list[str]]] = [("0001-cdc", batch1, header)]
    if scenario == "late":
        late = batch2.pop(1)
        batches.append(("0002-cdc", batch2, header))
        batches.append(("0003-cdc", [late, _change(snap[8], s(1011), "2026-10-03 09:00:00", "U",
                                                    status="SHIPPED")], header))
    else:
        batches.append(("0002-cdc", batch2, header))
    if scenario == "dirty":
        bad_scale = _change(snap[9], s(1012), "2026-10-03 09:10:00", "U", amount="12.345")
        bad_status = _change(snap[10], s(1013), "2026-10-03 09:11:00", "U", status="LOST")
        drifted = [*header, "channel"]
        batches.append(("0003-cdc", [
            {**_change(snap[8], s(1011), "2026-10-03 09:00:00", "U", status="SHIPPED"),
             "channel": "web"},
            {**bad_scale, "channel": "app"}, {**bad_status, "channel": "web"},
        ], drifted))
        batches.append(("0004-cdc", [{**bad_scale, "amount": "12.34"},
                                     {**bad_status, "status": "PAID"}], header))

    for batch_id, rows_, columns in batches:
        directory = destination / "cdc" / batch_id
        path = _write_csv(directory / "part-00000.csv", columns, rows_)
        seqs = [int(r["commit_seq"]) for r in rows_ if int(r["commit_seq"]) > WATERMARK]
        manifests.append(write_manifest(directory, stream=contract.name, batch_id=batch_id,
                                        kind="cdc", files=[path], seq_start=min(seqs),
                                        seq_end=max(seqs)))
    return manifests
