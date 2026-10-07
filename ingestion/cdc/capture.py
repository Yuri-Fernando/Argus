"""Snapshot-diff CDC capture — see package docstring for scope.

Algorithm (`CDCCapture.capture`):
  1. Load the previous snapshot for this source (empty on first run — every
     row is an INSERT, the conventional CDC "initial load").
  2. Hash every row's non-key columns (stable, order-independent) so a
     changed row can be detected without comparing every column by hand.
  3. Diff current vs. previous by key:
       - key in current only          -> INSERT
       - key in previous only          -> DELETE
       - key in both, hash differs     -> UPDATE (before/after values kept
                                            for every column that actually
                                            changed, not just "something
                                            changed")
       - key in both, hash identical   -> no changelog entry at all (this
                                            is what makes it *incremental*
                                            rather than a full diff dump)
  4. Append the new changelog rows (never overwritten) and persist the new
     snapshot (overwritten — it only ever represents "last known state").
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

import pandas as pd

logger = logging.getLogger("ingestion.cdc")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

ROOT = Path(__file__).resolve().parents[2]
CDC_ROOT = ROOT / "data" / "lakehouse" / "cdc"


class ChangeOp(str, Enum):
    INSERT = "insert"
    UPDATE = "update"
    DELETE = "delete"


def _row_hash(row: pd.Series, columns: list[str]) -> str:
    payload = json.dumps({c: _jsonable(row[c]) for c in columns}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _jsonable(value):
    if pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    return value


class CDCCapture:
    def __init__(self, source_name: str, key_column: str, cdc_root: Path = CDC_ROOT):
        self.source_name = source_name
        self.key_column = key_column
        self.cdc_root = Path(cdc_root)
        self.cdc_root.mkdir(parents=True, exist_ok=True)
        self.snapshot_path = self.cdc_root / f"{source_name}_snapshot.parquet"
        self.changelog_path = self.cdc_root / f"{source_name}_changelog.parquet"

    def _load_previous_snapshot(self) -> pd.DataFrame | None:
        if not self.snapshot_path.exists():
            return None
        return pd.read_parquet(self.snapshot_path)

    def _next_sequence_start(self) -> int:
        if not self.changelog_path.exists():
            return 1
        existing = pd.read_parquet(self.changelog_path)
        if existing.empty:
            return 1
        return int(existing["_cdc_sequence"].max()) + 1

    def capture(self, current_df: pd.DataFrame) -> pd.DataFrame:
        """Diff `current_df` against the last persisted snapshot for this
        source and return ONLY the newly detected changelog rows (the
        accumulated changelog on disk grows by this amount; it is never
        rewritten for past runs).
        """
        value_columns = [c for c in current_df.columns if c != self.key_column]
        previous = self._load_previous_snapshot()

        current_indexed = current_df.set_index(self.key_column, drop=False)
        current_hashes = current_df.apply(lambda r: _row_hash(r, value_columns), axis=1)
        current_indexed = current_indexed.assign(_cdc_hash=current_hashes.values)

        if previous is None or previous.empty:
            prev_indexed = pd.DataFrame(columns=list(current_df.columns) + ["_cdc_hash"]).set_index(
                pd.Index([], name=self.key_column)
            )
        else:
            prev_indexed = previous.set_index(self.key_column, drop=False)

        current_keys = set(current_indexed.index)
        previous_keys = set(prev_indexed.index)

        inserted_keys = current_keys - previous_keys
        deleted_keys = previous_keys - current_keys
        common_keys = current_keys & previous_keys

        changed_keys = [
            k for k in common_keys
            if prev_indexed.loc[k, "_cdc_hash"] != current_indexed.loc[k, "_cdc_hash"]
        ]

        sequence = self._next_sequence_start()
        captured_at = datetime.now(timezone.utc).isoformat()
        changelog_rows = []

        for key in sorted(inserted_keys, key=str):
            after = current_indexed.loc[key, value_columns].to_dict()
            changelog_rows.append(self._changelog_row(key, ChangeOp.INSERT, sequence, captured_at, None, after))
            sequence += 1

        for key in sorted(changed_keys, key=str):
            before = prev_indexed.loc[key, value_columns].to_dict()
            after = current_indexed.loc[key, value_columns].to_dict()
            changed_only = {c: {"before": _jsonable(before[c]), "after": _jsonable(after[c])}
                             for c in value_columns if _jsonable(before[c]) != _jsonable(after[c])}
            changelog_rows.append(
                self._changelog_row(key, ChangeOp.UPDATE, sequence, captured_at, before, after, changed_only)
            )
            sequence += 1

        for key in sorted(deleted_keys, key=str):
            before = prev_indexed.loc[key, value_columns].to_dict()
            changelog_rows.append(self._changelog_row(key, ChangeOp.DELETE, sequence, captured_at, before, None))
            sequence += 1

        new_changelog_df = pd.DataFrame(changelog_rows)
        self._persist(current_df, current_indexed, new_changelog_df)

        logger.info(
            "CDC[%s]: insert=%d update=%d delete=%d unchanged=%d",
            self.source_name, len(inserted_keys), len(changed_keys), len(deleted_keys),
            len(common_keys) - len(changed_keys),
        )
        return new_changelog_df

    def _changelog_row(self, key, op: ChangeOp, sequence: int, captured_at: str, before, after, changed_only=None):
        return {
            self.key_column: key,
            "_cdc_op": op.value,
            "_cdc_sequence": sequence,
            "_cdc_captured_at": captured_at,
            "_before_json": json.dumps({c: _jsonable(v) for c, v in before.items()}) if before is not None else None,
            "_after_json": json.dumps({c: _jsonable(v) for c, v in after.items()}) if after is not None else None,
            "_changed_fields_json": json.dumps(changed_only) if changed_only is not None else None,
        }

    def _persist(self, current_df: pd.DataFrame, current_indexed: pd.DataFrame, new_changelog_df: pd.DataFrame) -> None:
        snapshot_out = current_indexed.reset_index(drop=True)
        snapshot_out.to_parquet(self.snapshot_path, engine="pyarrow", index=False)

        if new_changelog_df.empty:
            return
        if self.changelog_path.exists():
            existing = pd.read_parquet(self.changelog_path)
            combined = pd.concat([existing, new_changelog_df], ignore_index=True)
        else:
            combined = new_changelog_df
        combined.to_parquet(self.changelog_path, engine="pyarrow", index=False)

    def read_full_changelog(self) -> pd.DataFrame:
        if not self.changelog_path.exists():
            return pd.DataFrame()
        return pd.read_parquet(self.changelog_path)
