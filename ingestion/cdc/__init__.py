"""Change Data Capture (CDC) — gap closure from
`Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt` §3 /
`IMPROVEMENTS_AND_RESEARCH.md` backlog #7.

Real incremental change capture via snapshot diffing: on every call, the
current full extract of a source table is compared against the previous
snapshot (persisted on disk) and only genuinely new/changed/removed rows
are emitted as a changelog (insert/update/delete), not a full re-copy.

Honest scope: this is snapshot-diff CDC (compare current vs. last-known
state), not log-based CDC (reading a database's WAL/binlog, e.g. Debezium)
-- that requires a real transactional database with replication enabled,
which this project's synthetic-CSV sources don't have. This is exactly the
IMPROVEMENTS_AND_RESEARCH.md backlog #7 item's own framing: "CDC real
(Debezium ou Databricks Delta CDF) em vez de Streams/Tasks simulados" was
flagged as "avaliar depois que o MVP estiver estável" -- this closes the
*mechanism* (real incremental diff, real changelog, real idempotency) over
the CRM source, the same source every other MDM/ML module in this repo
already treats as canonical.
"""
from __future__ import annotations

from ingestion.cdc.capture import CDCCapture, ChangeOp

__all__ = ["CDCCapture", "ChangeOp"]
