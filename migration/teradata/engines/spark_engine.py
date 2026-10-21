"""Engine real PySpark + Delta Lake (requer JVM + JARs do Delta, ou Databricks Runtime).

Mesma semântica do engine SQLite, implementada com expressões Spark e MERGE do Delta:
- contrato validado por expressões (``rlike`` + ``try_cast``/``try_to_timestamp``) — linhas
  inválidas vão para a tabela ``quarantine``; nada é arredondado em silêncio;
- Bronze = ledger insert-only por ``event_id`` (MERGE), colisão de payload = falha;
- Silver = MERGE com guarda ``s.commit_seq > t.commit_seq`` + tombstones;
- gaps de CDC, checkpoint, drift, audit trail e publicações da Gold em tabelas Delta.

Diferença honesta para o SQLite: Delta não tem transação multi-tabela. A ordem de escrita é
quarentena -> Bronze -> Silver -> gaps/drift -> checkpoint+batches (marcador de commit). Se o
job morrer no meio, o batch não aparece em ``batches`` e o retry reaplica tudo: o Bronze
deduplica por ``event_id`` e a Silver é reaplicada inteira (o MERGE com guarda de sequência é
idempotente). Só depois do gate de reconciliação a Gold é publicada.

Localmente usa tabelas por caminho; no Databricks o mesmo código roda com ``workdir`` num
Volume do Unity Catalog (ver databricks/resources).
"""
from __future__ import annotations

import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..contracts import (
    DATE_PATTERN, DECIMAL_PATTERN, INTEGER_PATTERN, TIMESTAMP_PATTERN, Contract, ContractError,
    DriftReport,
)
from ..extraction.manifest import Manifest, manifest_digest, verify_manifest
from ..model import NULL_TOKEN, SEPARATOR, IntegrityError, missing_ranges
from .sqlite_engine import BatchResult, FaultInjected, GapDetectedError

_INT_BOUNDS = {"BYTEINT": (-128, 127), "SMALLINT": (-32768, 32767),
               "INTEGER": (-(2**31), 2**31 - 1), "BIGINT": (-(2**63), 2**63 - 1)}


def create_spark(app_name: str = "ArgusTeradataModernization"):
    """SparkSession com Delta + AQE. No Databricks reaproveita a sessão do runtime."""
    from pyspark.sql import SparkSession

    builder = (
        SparkSession.builder.appName(app_name)
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.ansi.enabled", "true")
        .config("spark.sql.adaptive.enabled", "true")
        .config("spark.sql.adaptive.coalescePartitions.enabled", "true")
        .config("spark.sql.adaptive.skewJoin.enabled", "true")
        .config("spark.sql.shuffle.partitions", os.getenv("SPARK_SHUFFLE_PARTITIONS", "8"))
        .config("spark.databricks.delta.schema.autoMerge.enabled", "false")
    )
    if os.getenv("DATABRICKS_RUNTIME_VERSION"):
        return builder.getOrCreate()
    from delta import configure_spark_with_delta_pip

    builder = (
        builder.master(os.getenv("SPARK_MASTER", "local[2]"))
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog",
                "org.apache.spark.sql.delta.catalog.DeltaCatalog")
        .config("spark.ui.showConsoleProgress", "false")
    )
    return configure_spark_with_delta_pip(builder).getOrCreate()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class SparkEngine:
    name = "delta"

    def __init__(self, workdir: Path | str, contract: Contract, spark: Any = None,
                 fail_at: str | None = None) -> None:
        self.root = str(workdir).rstrip("/") + "/delta"
        self.contract = contract
        self._own_session = spark is None
        self.spark = spark or create_spark()
        self.fail_at = fail_at

    # ------------------------------------------------------------------ infraestrutura

    def _path(self, table: str) -> str:
        return f"{self.root}/{table}"

    def _exists(self, table: str) -> bool:
        from delta.tables import DeltaTable
        return DeltaTable.isDeltaTable(self.spark, self._path(table))

    def _read(self, table: str):
        return self.spark.read.format("delta").load(self._path(table))

    def _ensure(self, table: str, schema: str) -> None:
        if not self._exists(table):
            self.spark.createDataFrame([], schema).write.format("delta").save(self._path(table))

    def _append(self, table: str, rows: list[tuple], schema: str) -> None:
        self._ensure(table, schema)
        if rows:
            self.spark.createDataFrame(rows, schema).write.format("delta").mode("append").save(
                self._path(table))

    def _audit(self, batch: str | None, action: str, **detail: Any) -> None:
        self._append("audit_log", [(_now(), batch, action,
                                    json.dumps(detail, ensure_ascii=False, default=str))],
                     "ts STRING, batch_id STRING, action STRING, detail STRING")

    def _checkpoint(self) -> dict[str, Any] | None:
        if not self._exists("checkpoints"):
            return None
        rows = self._read("checkpoints").where(f"stream = '{self.contract.name}'").collect()
        return rows[0].asDict() if rows else None

    def _fault(self, step: str) -> None:
        if self.fail_at == step:
            raise FaultInjected(f"falha injetada em {step}")

    @property
    def _bronze_schema(self) -> str:
        cols = ", ".join(f"`{c.name}` {c.type.spark_type}" for c in self.contract.columns)
        return (f"{cols}, event_hash STRING, batch_id STRING, source_file STRING, "
                f"applied BOOLEAN, ingested_at STRING")

    @property
    def _silver_schema(self) -> str:
        c = self.contract
        cols = [f"`{n}` {c.column(n).type.spark_type}"
                for n in (c.key, *c.payload, c.sequence, c.event_id)]
        return ", ".join(cols) + ", deleted BOOLEAN"

    # ------------------------------------------------------------------ leitura + contrato

    def _load(self, manifest: Manifest):
        """Lê os CSVs como texto, aplica o contrato e separa válidos x quarentena."""
        from pyspark.sql import functions as F

        c = self.contract
        frames, extra = [], set()
        for data_path in manifest.data_paths:
            with data_path.open(newline="", encoding=manifest.format.encoding) as handle:
                header = next(csv.reader(handle, delimiter=manifest.format.delimiter), [])
            drift = c.check_header(header)
            if drift.breaking:
                raise ContractError(f"Schema drift breaking em {data_path.name}: faltam "
                                    f"{list(drift.missing)}")
            extra.update(drift.extra)
            schema = ", ".join(f"`{h}` STRING" for h in header)
            frame = (self.spark.read.format("csv").option("header", "true")
                     .option("sep", manifest.format.delimiter)
                     .option("encoding", manifest.format.encoding)
                     .option("mode", "FAILFAST").schema(schema).load(str(data_path))
                     .select(*[F.col(f"`{n}`") for n in c.names])
                     .withColumn("_source_file", F.lit(data_path.name)))
            frames.append(frame)
        raw = frames[0]
        for frame in frames[1:]:
            raw = raw.unionByName(frame)

        is_delete = F.trim(F.col(f"`{c.op}`")) == F.lit(c.delete_op)
        normalized, checks = [], []
        for col in c.columns:
            src = F.col(f"`{col.name}`")
            text = F.when(F.trim(src) == "", F.lit(None)).otherwise(src)
            trimmed = F.trim(text)
            t = col.type
            if t.base in ("VARCHAR", "CHAR"):
                value = F.rtrim(text) if t.base == "CHAR" else text
                bad = value.isNotNull() & (F.length(value) > F.lit(t.length))
                reason = f"excede {t.base}({t.length})"
            elif t.base == "DECIMAL":
                int_part = F.regexp_replace(F.regexp_extract(trimmed, DECIMAL_PATTERN, 2), "^0+", "")
                frac = F.regexp_extract(trimmed, DECIMAL_PATTERN, 3)
                ok = (trimmed.rlike(DECIMAL_PATTERN) & (F.length(frac) <= F.lit(t.scale))
                      & (F.length(int_part) <= F.lit((t.precision or 0) - (t.scale or 0))))
                value = F.when(ok, trimmed.cast(t.spark_type))
                bad = text.isNotNull() & ~ok
                reason = f"DECIMAL inválido ou fora de DECIMAL({t.precision},{t.scale})"
            elif t.base == "TIMESTAMP":
                parsed = F.expr("try_to_timestamp(regexp_replace(trim(`{0}`), 'T', ' '), "
                                "'yyyy-MM-dd HH:mm:ss')".format(col.name))
                ok = trimmed.rlike(TIMESTAMP_PATTERN) & parsed.isNotNull()
                value = F.when(ok, parsed)
                bad = text.isNotNull() & ~ok
                reason = "TIMESTAMP(0) inválido"
            elif t.base == "DATE":
                parsed = F.expr(f"try_to_timestamp(trim(`{col.name}`), 'yyyy-MM-dd')").cast("date")
                ok = trimmed.rlike(DATE_PATTERN) & parsed.isNotNull()
                value = F.when(ok, parsed)
                bad = text.isNotNull() & ~ok
                reason = "DATE inválido"
            else:
                low, high = _INT_BOUNDS[t.base]
                as_dec = F.expr(f"try_cast(trim(`{col.name}`) AS DECIMAL(38,0))")
                ok = (trimmed.rlike(INTEGER_PATTERN) & as_dec.isNotNull()
                      & (as_dec >= F.lit(low)) & (as_dec <= F.lit(high)))
                value = F.when(ok, trimmed.cast(t.spark_type))
                bad = text.isNotNull() & ~ok
                reason = f"{t.base} inválido"
            checks.append(F.when(bad, F.lit(f"{col.name}: {reason}")))
            if not col.nullable:
                null_bad = text.isNull() & ~(is_delete & F.lit(col.delete_may_be_null))
                checks.append(F.when(null_bad, F.lit(f"{col.name}: NULL não permitido")))
            if col.allowed is not None:
                checks.append(F.when(value.isNotNull() & ~value.cast("string").isin(*col.allowed),
                                     F.lit(f"{col.name}: valor fora do domínio "
                                           f"{list(col.allowed)}")))
            if col.min_value is not None:
                checks.append(F.when(value.isNotNull() & (value < F.lit(str(col.min_value))
                                                          .cast(t.spark_type)),
                                     F.lit(f"{col.name}: menor que o mínimo {col.min_value}")))
            normalized.append(value.alias(col.name))

        staged = raw.select(*normalized, F.col("_source_file"),
                            F.filter(F.array(*checks), lambda x: x.isNotNull()).alias("_violations"),
                            F.to_json(F.struct(*[F.col(f"`{n}`") for n in c.names])).alias("_raw"))
        staged = staged.cache()
        valid = staged.where(F.size("_violations") == 0).drop("_violations", "_raw")
        quarantined = staged.where(F.size("_violations") > 0)
        canon = [F.coalesce(F.col(f"`{n}`").cast("string"), F.lit(NULL_TOKEN)) for n in c.names]
        valid = valid.withColumn("event_hash", F.sha2(F.concat_ws(SEPARATOR, *canon), 256))
        return valid, quarantined, DriftReport(extra=tuple(sorted(extra))), staged

    # ------------------------------------------------------------------ batch

    def apply_batch(self, manifest_path: Path, gap_policy: str | None = None) -> dict[str, Any]:
        from delta.tables import DeltaTable
        from pyspark.sql import functions as F
        from pyspark.sql.window import Window

        c = self.contract
        gap_policy = gap_policy or c.extras.get("gap_policy", "fail")
        manifest = verify_manifest(manifest_path)
        if manifest.stream != c.name:
            raise ContractError(f"Manifesto do stream {manifest.stream!r} não casa com o contrato")
        digest = manifest_digest(manifest_path)
        batch_id = manifest.batch_id
        self._ensure("batches", "batch_id STRING, manifest_sha256 STRING, kind STRING, "
                                "status STRING, result STRING, finished_at STRING")
        prior = self._read("batches").where(F.col("batch_id") == batch_id).collect()
        if prior:
            if prior[0]["manifest_sha256"] != digest:
                raise IntegrityError(f"batch_id {batch_id} reutilizado com manifesto diferente")
            self._audit(batch_id, "batch_replay_skipped", manifest_sha256=digest)
            return BatchResult(batch_id=batch_id, status="replay_skipped").as_dict()

        try:
            return self._apply(manifest, digest, gap_policy, DeltaTable, F, Window)
        except Exception as exc:
            self._audit(batch_id, "batch_failed", error=f"{type(exc).__name__}: {exc}")
            raise

    def _apply(self, manifest: Manifest, digest: str, gap_policy: str, DeltaTable, F, Window):
        c = self.contract
        batch_id = manifest.batch_id
        ckpt = self._checkpoint()
        if manifest.kind == "snapshot":
            if ckpt is not None:
                raise IntegrityError("Snapshot já carregado para este stream")
            watermark = high = int(manifest.source_watermark or 0)
        else:
            if ckpt is None:
                raise IntegrityError("Batch de CDC recebido antes do snapshot inicial")
            watermark, high = int(ckpt["snapshot_watermark"]), int(ckpt["high_watermark"])

        valid, quarantined, drift, staged = self._load(manifest)
        try:
            key, seq, eid, op = (f"`{c.key}`", f"`{c.sequence}`", f"`{c.event_id}`", f"`{c.op}`")
            conflicts = (valid.groupBy(eid).agg(F.countDistinct("event_hash").alias("v"))
                         .where("v > 1").limit(1).count())
            if conflicts:
                raise IntegrityError(f"event_id repetido com payload diferente no batch {batch_id}")
            total_valid = valid.count()
            events = valid.dropDuplicates([c.event_id])
            n_events = events.count()
            result = BatchResult(batch_id=batch_id, status="committed", checkpoint_before=high,
                                 duplicate_events=total_valid - n_events,
                                 drift_extra_columns=list(drift.extra))

            if manifest.kind == "snapshot":
                bad = events.where((F.col(seq) != F.lit(watermark)) | (F.col(op) != "I")).count()
                dup_keys = events.groupBy(key).count().where("count > 1").limit(1).count()
                if bad or dup_keys:
                    raise IntegrityError("Snapshot inconsistente (watermark/op/chave duplicada)")
            else:
                ambiguous = (events.groupBy(key, seq).agg(F.countDistinct(eid).alias("n"))
                             .where("n > 1").limit(1).count())
                if ambiguous:
                    raise IntegrityError("Sequência ambígua: mesma chave e commit_seq com dois "
                                         "eventos")

            # --- gaps (sequências entregues acima do checkpoint)
            q_seq = F.expr(f"try_cast(get_json_object(_raw, '$.{c.sequence}') AS BIGINT)")
            delivered_df = events.select(F.col(seq).alias("s")).union(
                quarantined.select(q_seq.alias("s")))
            if self._exists("bronze"):
                delivered_df = delivered_df.union(self._read("bronze").select(F.col(seq).alias("s")))
            if self._exists("quarantine"):
                delivered_df = delivered_df.union(self._read("quarantine").select(
                    F.col("commit_seq").alias("s")))
            delivered = [r["s"] for r in delivered_df.where(F.col("s") > high).distinct().collect()]
            if manifest.kind == "cdc" and delivered:
                gaps = missing_ranges(delivered, high + 1, max(delivered))
                if gaps:
                    result.gaps = [list(g) for g in gaps]
                    if gap_policy == "fail":
                        raise GapDetectedError(f"Gap de CDC no batch {batch_id}: {gaps} "
                                               f"(checkpoint={high})")

            # --- quarentena (idempotente por batch + hash da linha bruta)
            self._ensure("quarantine", "batch_id STRING, source_file STRING, row_hash STRING, "
                                       "event_id STRING, commit_seq BIGINT, reasons STRING, "
                                       "raw STRING, resolved_by_batch STRING")
            q_rows = quarantined.select(
                F.lit(batch_id).alias("batch_id"), F.col("_source_file").alias("source_file"),
                F.sha2(F.col("_raw"), 256).alias("row_hash"),
                F.get_json_object("_raw", f"$.{c.event_id}").alias("event_id"),
                q_seq.alias("commit_seq"), F.to_json("_violations").alias("reasons"),
                F.col("_raw").alias("raw"), F.lit(None).cast("string").alias("resolved_by_batch"))
            result.quarantined = quarantined.count()
            (DeltaTable.forPath(self.spark, self._path("quarantine")).alias("t")
             .merge(q_rows.alias("s"), "t.batch_id = s.batch_id AND t.row_hash = s.row_hash")
             .whenNotMatchedInsertAll().execute())

            # --- Bronze: ledger insert-only por event_id
            covered = (F.lit(manifest.kind == "cdc") & (F.col(seq) <= F.lit(watermark)))
            bronze_new = events.select(
                *[F.col(f"`{n}`") for n in c.names], "event_hash",
                F.lit(batch_id).alias("batch_id"), F.col("_source_file").alias("source_file"),
                (~covered).alias("applied"), F.lit(_now()).alias("ingested_at"))
            self._ensure("bronze", self._bronze_schema)
            bronze = self._read("bronze")
            same_id = F.col(f"s.{eid}") == F.col(f"t.{eid}")
            clash = (bronze_new.alias("s").join(bronze.alias("t"), same_id)
                     .where(F.col("s.event_hash") != F.col("t.event_hash")).limit(1).count())
            if clash:
                raise IntegrityError("event_id já existe no Bronze com payload diferente")
            if manifest.kind == "cdc":
                same_seq = F.col(f"s.{seq}") == F.col(f"t.{seq}")
                seq_clash = (bronze_new.alias("s").join(bronze.alias("t"), same_seq)
                             .where((F.col(f"s.{eid}") != F.col(f"t.{eid}"))
                                    & (F.col(f"s.{seq}") > F.lit(watermark)))
                             .limit(1).count())
                if seq_clash:
                    raise IntegrityError(f"{c.sequence} já pertence a outro evento no Bronze")
            already = bronze_new.join(bronze.select(c.event_id), c.event_id, "left_semi").count()
            result.duplicate_events += already
            result.new_events = n_events - already
            result.covered_by_snapshot = (bronze_new.where(~F.col("applied"))
                                          .join(bronze.select(c.event_id), c.event_id, "left_anti")
                                          .count())
            (DeltaTable.forPath(self.spark, self._path("bronze")).alias("t")
             .merge(bronze_new.alias("s"), f"t.{eid} = s.{eid}")
             .whenNotMatchedInsertAll().execute())
            self._fault("after_bronze")

            # --- Silver: MERGE com guarda de sequência e tombstone
            silver_cols = (c.key, *c.payload, c.sequence, c.event_id)
            order = Window.partitionBy(key).orderBy(F.col(seq).desc())
            latest = (events.where(~covered)
                      .withColumn("_rn", F.row_number().over(order)).where("_rn = 1")
                      .select(*[F.col(f"`{n}`") for n in silver_cols],
                              (F.col(op) == c.delete_op).alias("deleted")))
            self._ensure("silver", self._silver_schema)
            merge = (DeltaTable.forPath(self.spark, self._path("silver")).alias("t")
                     .merge(latest.alias("s"), f"t.{key} = s.{key}")
                     .whenMatchedUpdateAll(condition=f"s.{seq} > t.{seq}")
                     .whenNotMatchedInsertAll())
            merge.execute()
            metrics = (DeltaTable.forPath(self.spark, self._path("silver")).history(1)
                       .select("operationMetrics").collect()[0][0] or {})
            result.silver_changes = (int(metrics.get("numTargetRowsUpdated", 0))
                                     + int(metrics.get("numTargetRowsInserted", 0)))
            self._fault("after_silver")

            # --- quarentena resolvida, gaps, drift
            quarantine_tbl = DeltaTable.forPath(self.spark, self._path("quarantine"))
            ids = self._read("bronze").select(F.col(eid).alias("bid"))
            quarantine_tbl.alias("t").merge(
                ids.alias("s"), "t.event_id = s.bid AND t.resolved_by_batch IS NULL"
            ).whenMatchedUpdate(set={"resolved_by_batch": F.lit(batch_id)}).execute()
            delivered_now = {r["s"] for r in self._read("bronze").select(F.col(seq).alias("s"))
                             .union(self._read("quarantine").select(F.col("commit_seq").alias("s")))
                             .where(F.col("s") > high).distinct().collect()}
            new_high = high
            while new_high + 1 in delivered_now:
                new_high += 1
            self._ensure("cdc_gaps", "stream STRING, gap_start BIGINT, gap_end BIGINT, "
                                     "detected_batch STRING, resolved_batch STRING")
            if result.gaps:
                gaps_df = self.spark.createDataFrame(
                    [(c.name, g[0], g[1], batch_id, None) for g in result.gaps],
                    "stream STRING, gap_start BIGINT, gap_end BIGINT, detected_batch STRING, "
                    "resolved_batch STRING")
                (DeltaTable.forPath(self.spark, self._path("cdc_gaps")).alias("t")
                 .merge(gaps_df.alias("s"), "t.stream = s.stream AND t.gap_start = s.gap_start "
                                            "AND t.gap_end = s.gap_end")
                 .whenNotMatchedInsertAll().execute())
            DeltaTable.forPath(self.spark, self._path("cdc_gaps")).update(
                condition=(F.col("resolved_batch").isNull() & (F.col("gap_end") <= new_high)),
                set={"resolved_batch": F.lit(batch_id)})
            self._append("schema_drift", [(batch_id, col, "additive_ignored")
                                          for col in drift.extra],
                         "batch_id STRING, column_name STRING, kind STRING")

            # --- marcador de commit: checkpoint + batches (por último)
            result.checkpoint_after = new_high
            ckpt_df = self.spark.createDataFrame(
                [(c.name, watermark, new_high, batch_id, _now())],
                "stream STRING, snapshot_watermark BIGINT, high_watermark BIGINT, "
                "last_batch STRING, updated_at STRING")
            self._ensure("checkpoints", "stream STRING, snapshot_watermark BIGINT, "
                                        "high_watermark BIGINT, last_batch STRING, updated_at STRING")
            (DeltaTable.forPath(self.spark, self._path("checkpoints")).alias("t")
             .merge(ckpt_df.alias("s"), "t.stream = s.stream")
             .whenMatchedUpdateAll().whenNotMatchedInsertAll().execute())
            self._append("batches", [(batch_id, digest, manifest.kind, result.status,
                                      json.dumps(result.as_dict()), _now())],
                         "batch_id STRING, manifest_sha256 STRING, kind STRING, status STRING, "
                         "result STRING, finished_at STRING")
            self._audit(batch_id, "batch_committed", **result.as_dict())
            return result.as_dict()
        finally:
            staged.unpersist()

    # ------------------------------------------------------------------ Gold + leitura

    def build_gold_staging(self) -> None:
        from pyspark.sql import functions as F
        gold = (self._read("silver").where("NOT deleted").groupBy("region", "status")
                .agg(F.count("*").alias("orders"), F.sum("amount").alias("revenue")))
        (gold.write.format("delta").mode("overwrite").option("overwriteSchema", "true")
         .save(self._path("gold_staging")))

    def read_silver(self) -> dict[str, dict[str, str | None]]:
        from pyspark.sql import functions as F
        c = self.contract
        cols = [c.key, *c.payload, c.sequence, c.event_id]
        rows = self._read("silver").select(
            *[F.col(f"`{n}`").cast("string").alias(n) for n in cols],
            F.when(F.col("deleted"), "true").otherwise("false").alias("deleted")).collect()
        return {str(r[c.key]): {n: r[n] for n in c.target_columns} for r in rows}

    def read_gold(self, staging: bool = False) -> dict[tuple[str, str], tuple[int, str]]:
        table = "gold_staging" if staging else "gold"
        if not self._exists(table):
            return {}
        return {(r["region"], r["status"]): (int(r["orders"]), str(r["revenue"]))
                for r in self._read(table).selectExpr(
                    "region", "status", "orders", "CAST(revenue AS STRING) AS revenue").collect()}

    def publish_gold(self, report: dict[str, Any]) -> int:
        from delta.tables import DeltaTable
        checksum = str(report.get("target", {}).get("checksum"))
        schema = "version BIGINT, published_at STRING, silver_checksum STRING, gold_delta_version BIGINT, report STRING"
        self._ensure("gold_publications", schema)
        last = (self._read("gold_publications").orderBy("version", ascending=False).limit(1)
                .collect())
        if last and last[0]["silver_checksum"] == checksum and self._exists("gold"):
            staging, current = self._read("gold_staging"), self._read("gold")
            if staging.exceptAll(current).count() == 0 and current.exceptAll(staging).count() == 0:
                self._audit(None, "gold_publication_unchanged", version=last[0]["version"])
                return int(last[0]["version"])
        (self._read("gold_staging").write.format("delta").mode("overwrite")
         .option("overwriteSchema", "true").save(self._path("gold")))
        delta_version = DeltaTable.forPath(self.spark, self._path("gold")).history(1).collect()[0]["version"]
        version = (int(last[0]["version"]) + 1) if last else 1
        self._append("gold_publications", [(version, _now(), checksum, int(delta_version),
                                            json.dumps(report, ensure_ascii=False, default=str))],
                     schema)
        self._audit(None, "gold_published", version=version, gold_delta_version=delta_version)
        return version

    def record_gate_failure(self, report: dict[str, Any]) -> None:
        self._audit(None, "gold_publication_blocked", reasons=report.get("gate_reasons", []))

    def operational_state(self) -> dict[str, Any]:
        def rows(table: str, where: str | None = None, cols: str = "*") -> list[dict[str, Any]]:
            if not self._exists(table):
                return []
            df = self._read(table)
            if where:
                df = df.where(where)
            return [r.asDict() for r in df.selectExpr(*cols.split(",")).collect()]

        def count(table: str) -> int:
            return self._read(table).count() if self._exists(table) else 0

        return {
            "checkpoint": self._checkpoint(),
            "open_gaps": rows("cdc_gaps", "resolved_batch IS NULL",
                              "gap_start,gap_end,detected_batch"),
            "resolved_gaps": rows("cdc_gaps", "resolved_batch IS NOT NULL",
                                  "gap_start,gap_end,detected_batch,resolved_batch"),
            "open_quarantine": rows("quarantine", "resolved_by_batch IS NULL",
                                    "batch_id,event_id,commit_seq,reasons"),
            "quarantine_total": count("quarantine"),
            "schema_drift": rows("schema_drift"),
            "bronze_events": count("bronze"),
            "batches": sorted(r["batch_id"] for r in rows("batches")),
            "gold_publications": count("gold_publications"),
            "audit_events": count("audit_log"),
        }

    def explain(self) -> dict[str, str]:
        """Planos físicos (formatted) das consultas centrais, para evidência de otimização."""
        from pyspark.sql import functions as F
        silver = self._read("silver")
        gold = (silver.where("NOT deleted").groupBy("region", "status")
                .agg(F.count("*").alias("orders"), F.sum("amount").alias("revenue")))
        bronze = self._read("bronze")
        latest_join = bronze.join(silver.select(self.contract.key, self.contract.sequence),
                                  [self.contract.key, self.contract.sequence], "left_semi")
        utils = self.spark._jvm.PythonSQLUtils
        return {name: utils.explainString(df._jdf.queryExecution(), "formatted")
                for name, df in (("gold_aggregate", gold),
                                 ("bronze_silver_semi_join", latest_join))}

    def close(self) -> None:
        if self._own_session:
            self.spark.stop()
