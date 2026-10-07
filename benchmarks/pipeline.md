# Pipeline benchmarks

What this measures and why: throughput and reliability of the ingestion → Bronze → Silver → Gold
pipeline (Databricks jobs / Databricks Asset Bundles, [ARCHITECTURE.md §6](../ARCHITECTURE.md#6-layer-3--lakehouse-azure-databricks)).
A pipeline that "works" in a demo but silently degrades in throughput or fails intermittently
isn't production-like — these numbers are what makes "it runs" a checkable claim instead of an
assumption.

| Metric | Value | Date measured | Sprint | Notes |
|---|---|---|---|---|
| processing_time | 8.537 s | 2026-10-06 | Sprint 20 | Full Bronze→Silver→DQ run, 92,500 rows total, 5 synthetic tables (`crm_customer`, `support_ticket`, `web_event`, `campaign_interaction`, `payment_finance`); measured by `benchmarks/run_pipeline_benchmark.py` wrapping the real `lakehouse.run_pipeline.run()` call, no mocks. |
| records_per_second | 10,835.6 | 2026-10-06 | Sprint 20 | `total_rows / total_seconds` from the same run. |
| failure_rate | 1.13% | 2026-10-06 | Sprint 20 | `total_quarantined / total_rows` (1,045 / 92,500) — the real DQ engine's hard-rule quarantine decisions (synthetic `dirty_rates`), not an estimate. |

**Honest limitation**: these are single-laptop pandas numbers (see `lakehouse/bronze/common.py`'s
docstring on the local-first default engine), **not** a Databricks cluster run — they measure this
pipeline's local-first path, not distributed production throughput. Raw per-table breakdown and the
exact run this table was built from: `data/lakehouse/benchmarks/pipeline_benchmark.json` (gitignored,
regenerate with `python benchmarks/run_pipeline_benchmark.py`).

## Cost estimate (documented extrapolation, not an invoice)

| Metric | Value | Basis |
|---|---|---|
| Public price cited | $0.15 / DBU-hour | [Azure Databricks pricing — Jobs Compute](https://azure.microsoft.com/en-us/pricing/details/databricks/), list price as of 2026-10-06 |
| Assumed cluster DBU rate | 0.75 DBU/hour | Small single-node Jobs Compute instance class (e.g. `Standard_DS3_v2`), per Databricks' published DBU-rate tables — an assumption, not a provisioned cluster |
| Estimated cost for this run | $0.000267 | `8.537s / 3600 * 0.75 DBU/h * $0.15/DBU-h` |
| Estimated cost per 1M records | $0.0029 | Linear extrapolation from the run above |

This is **not** a real cloud bill — it is the documented arithmetic of taking this run's real
wall-clock duration and pricing it against a publicly cited Databricks list price, so the number is
reproducible and falsifiable rather than invented. A real Databricks Jobs cluster would have
different (likely higher, due to cluster startup overhead) wall-clock time for the same logical
work; this benchmark does not claim otherwise.

## Related

[ARCHITECTURE.md §17](../ARCHITECTURE.md#17-layer-14--observability--finops) ·
[IMPROVEMENTS_AND_RESEARCH.md](../IMPROVEMENTS_AND_RESEARCH.md) backlog item 5 (FinOps cost guardrails) ·
`benchmarks/run_pipeline_benchmark.py` · `tests/benchmarks/test_pipeline_benchmark.py`
