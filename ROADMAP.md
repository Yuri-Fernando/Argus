# Roadmap

16 sprints across 8 phases. Each sprint is a real, demoable increment — never build two layers half-finished in parallel. Every sprint lists **what "done" looks like** so this can't quietly turn into an endless architecture doc.

Legend: 🟢 not started · 🟡 in progress · ✅ done — update as you go, this file is meant to be a living tracker, not just a plan.

---

## Phase 0 — Foundation

### Sprint 0 — Repo & local dev environment 🟢
**Goal:** anyone can clone the repo and have the local stack running in under 10 minutes.
- [ ] `docker-compose up` brings up MinIO, Postgres, MLflow, Prometheus, Grafana
- [ ] `make seed` downloads Olist + generates all synthetic data
- [ ] `pytest` runs (even if trivially, against `tests/data/test_no_real_pii.py`)
- [ ] CI (`ci.yml`) runs lint + tests on every PR
- **Acceptance criteria:** fresh clone → `make install && make up && make seed && make test` succeeds with zero manual steps.

### Sprint 1 — Data Lake & ingestion 🟢
**Goal:** raw data lands, untouched, in a structured lake.
- [ ] `ingestion/olist/` loads Olist CSVs into `adls/raw/olist/` (local: MinIO)
- [ ] `ingestion/api/` + synthetic generators load CRM/Marketing/Support/Web/Finance into `adls/raw/*`
- [ ] Landing → Raw promotion is idempotent (safe to re-run)
- [ ] Terraform `modules/azure/adls` provisions the real ADLS Gen2 container (cloud, optional at this stage)
- **Acceptance criteria:** `adls/raw/` contains all 6 sources with a manifest file recording row counts and ingestion timestamp.

---

## Phase 1 — Data Engineering (Lakehouse)

### Sprint 2 — Bronze & Silver (Databricks + PySpark) 🟢
**Goal:** Medallion Bronze/Silver implemented and Unity-Catalog-registered.
- [ ] `lakehouse/bronze/` — Delta tables, one notebook/job per source, minimal transform
- [ ] `lakehouse/silver/` — dedup (structural), casting, standardization, schema enforcement
- [ ] Unity Catalog: `customer_intelligence.bronze.*` / `.silver.*` registered with column comments
- [ ] Databricks Asset Bundle (`databricks/workflows/`) deploys the Bronze→Silver job declaratively
- **Acceptance criteria:** `silver.customer`, `silver.order`, `silver.web_event` etc. queryable in Databricks SQL with row counts matching raw ± dedup.

### Sprint 3 — Data Quality framework 🟢
**Goal:** the platform measures its own trustworthiness.
- [ ] GX Core suites for every Silver table (`data_quality/expectations/`)
- [ ] Checkpoints wired into the Databricks job (fail/quarantine on breach)
- [ ] `dq_score` computed per dataset + overall, published as GX Data Docs
- [ ] `data_quality.yml` CI workflow runs the suite on every PR touching `lakehouse/`
- **Acceptance criteria:** intentionally corrupting a field in the synthetic generator causes the Checkpoint to fail and the row to land in `quarantine/`.

---

## Phase 2 — MDM & Trusted Customer Data

### Sprint 4 — Entity Resolution (deterministic + fuzzy) 🟢
**Goal:** exact and near-duplicate customers are linked.
- [ ] `mdm/matching/deterministic.py` — email/phone/document_hash exact match
- [ ] `mdm/matching/fuzzy.py` — Jaro-Winkler + Levenshtein similarity scoring
- [ ] Benchmarked against `crm_customers_ground_truth.csv` (precision/recall/F1 reported)
- **Acceptance criteria:** fuzzy matcher recall ≥ 0.85 on the synthetic ground truth at a documented precision floor.

### Sprint 5 — ML-based matching + Golden Record 🟢
**Goal:** `gold.dim_customer` exists with a `master_customer_id` and full survivorship audit trail.
- [ ] `mdm/matching/ml_model.py` — Random Forest/XGBoost classifier over similarity features, tracked in MLflow
- [ ] `mdm/golden_record/` — survivorship rules (DATA_MODEL.md §4) + `survivorship_log/`
- [ ] `mdm/entity_resolution/evaluation/` — final match-quality report vs. ground truth
- **Acceptance criteria:** ML matcher F1 beats the fuzzy-only baseline from Sprint 4 on the same benchmark; every merge has a survivorship log entry.

### Sprint 6 — Customer Graph 🟢
**Goal:** relationship structure surfaces what row-by-row matching misses.
- [ ] `graph/networkx/build_graph.py` — Customer/Email/Phone/Address/Order/Product/Seller nodes
- [ ] `graph/algorithms/` — centrality, connected components, community detection
- [ ] Cross-check: does the graph flag any duplicate cluster the ML matcher missed?
- **Acceptance criteria:** at least one report (`graph/queries/duplicate_clusters.md`) showing clusters found via graph analysis alone.

---

## Phase 3 — Warehouse, Semantics & BI

### Sprint 7 — Gold dimensional model + Snowflake DWH 🟢
**Goal:** `fact_orders`/`dim_customer` etc. live in both Delta Gold and Snowflake CORE.
- [ ] `lakehouse/gold/` — dimensional model build (DATA_MODEL.md §3)
- [ ] `terraform/modules/snowflake/` provisions database/schemas/warehouse/roles
- [ ] `snowflake/tables/` DDL + Streams/Tasks for incremental Databricks→Snowflake sync
- **Acceptance criteria:** a row inserted in Databricks Gold appears in Snowflake CORE within one Task cycle, values matching exactly.

### Sprint 8 — Semantic Layer (dbt/MetricFlow + UC Metric Views + Snowflake Semantic Views) 🟢
**Goal:** one metric, one definition, in three consumable forms.
- [ ] `docs/semantic-dictionary.md` — canonical definitions (Revenue, AOV, Churn, CLV, NPS, Delivery SLA...)
- [ ] `dbt/models/marts/` + MetricFlow semantic models
- [ ] Unity Catalog Metric View equivalents
- [ ] Snowflake Semantic View equivalents
- **Acceptance criteria:** the same question ("What was Revenue last month?") returns the identical number from all three implementations — this is an actual automated test (`tests/data/test_metric_parity.py`), not a manual check.

### Sprint 9 — Power BI 🟢
**Goal:** 5 report pages live, sourced only from the semantic layer.
- [ ] `powerbi/semantic_model/` connects to Snowflake Semantic Views
- [ ] Executive Overview, Customer Intelligence, Operations, Data Quality, Platform Observability pages
- **Acceptance criteria:** every visual's tooltip/data-source trace leads back to a semantic-layer object, never a raw table.

---

## Phase 4 — Data Science / ML

### Sprint 10 — Feature engineering + Churn model 🟢
**Goal:** a tracked, explainable churn model.
- [ ] `ml/features/` — RFM, engagement, support, graph-derived features
- [ ] `ml/churn/` — Logistic Regression, Random Forest, Gradient Boosting compared on ROC-AUC/F1/PR-AUC/calibration
- [ ] `ml/explainability/` — SHAP values attached to every prediction
- [ ] MLflow Model Registry entry, promoted to `Staging`
- **Acceptance criteria:** champion model registered, its SHAP explanation demoable for at least 3 example customers.

### Sprint 11 — Segmentation 🟢
**Goal:** every customer has a segment.
- [ ] `ml/segmentation/` — KMeans over RFM/engagement, `VIP/Loyal/Potential/At Risk/Inactive`
- **Acceptance criteria:** segment distribution reported and sane (no >90%-in-one-bucket collapse).

---

## Phase 5 — GenAI / RAG

### Sprint 12 — Document Intelligence + RAG 🟢
**Goal:** the platform can answer policy questions grounded in real documents.
- [ ] `rag/parsing/` — `AI_PARSE_DOCUMENT`/`AI_EXTRACT` over the 4 synthetic policy docs
- [ ] `rag/embeddings/` + Cortex Search index
- [ ] `rag/evaluation/` — golden Q&A set, retrieval precision measured
- [ ] `rag/local_stack/` — local-first equivalent (Crawl4AI ingestion + Docling parsing + ChromaDB/FAISS index, [ADR-011](docs/decisions/ADR-011-local-rag-stack.md)) mirroring the Snowflake pipeline stage-for-stage
- [ ] `agents/knowledge_ingestion/agent.py` — Agno-based Knowledge Ingestion Agent choosing Crawl4AI vs. Docling vs. static read per source, writing into `rag/local_stack/vector_store.py`
- [ ] ChromaDB vs. FAISS retrieval precision@k compared and recorded, same golden set as the Cortex Search path
- **Acceptance criteria:** retrieval precision@3 ≥ 0.8 on the golden set.

---

## Phase 6 — Agentic AI / MCP

### Sprint 13 — Custom MCP server 🟢
**Goal:** a working MCP server exposing platform data as tools.
- [ ] `mcp/server/` — implements the tool list in ARCHITECTURE.md §15
- [ ] Connected and tested from Claude Desktop / Claude Code
- **Acceptance criteria:** `get_customer_churn(customer_id)` and `get_data_quality()` return correct live data end-to-end through MCP.

### Sprint 14 — Agents (LangGraph) + human-in-the-loop 🟢
**Goal:** the four agents from ARCHITECTURE.md §15 work and never auto-execute unsupervised.
- [ ] Customer Intelligence Agent, Data Quality Agent, Recommendation Agent, Monitoring Agent
- [ ] Human-in-the-loop approval gate on every write/recommendation action
- [ ] `agents/*/evaluation/` — golden question sets + LLM-as-judge scoring, including prompt-injection test cases
- [ ] `agents/llm_gateway/` — multi-model router (`complete(prompt, task_type)`) wired in as the LLM call path for at least one agent, with a documented cost/latency/quality comparison across Azure OpenAI/OpenAI/Gemini/DeepSeek ([ADR-012](docs/decisions/ADR-012-llm-gateway-multimodel.md))
- [ ] `agents/memory/` — short-term (per-thread) and long-term (per-customer, vector-store-backed, traceable) memory wired into the Customer Intelligence Agent ([ADR-013](docs/decisions/ADR-013-agent-memory.md))
- [ ] `ml/reinforcement/next_best_action.py` — contextual bandit extension, gated by the same approval queue as every other recommendation
- **Acceptance criteria:** the Recommendation Agent's suggestion queue requires explicit approval before any downstream action is logged as "executed."

### Sprint 15 — Databricks Managed MCP + Cortex Agents + Power BI MCP (experimental) 🟢
**Goal:** compare three ways of asking the same question.
- [ ] Databricks Genie MCP wired up (GA — production-like)
- [ ] Snowflake Cortex Agents wired up (GA — production-like), evaluated against the golden-question harness from ARCHITECTURE.md §12
- [ ] Power BI MCP wired up and clearly labeled experimental (Public Preview)
- **Acceptance criteria:** `benchmarks/` records latency + accuracy for the same 10 questions asked through all three paths.

---

## Phase 7 — Enterprise hardening

### Sprint 16 — Governance, Security, Observability, IaC, FinOps 🟢
**Goal:** the platform looks and behaves like an audited enterprise system.
- [ ] Unity Catalog RBAC + masking policies; Snowflake RBAC + row-access policies
- [ ] Microsoft Purview connected to Unity Catalog
- [ ] `governance/lgpd.md`, `governance/pii.md`, `governance/access_control.md` finalized
- [ ] OpenTelemetry traces across pipeline/ML/LLM/MCP, Prometheus + Grafana dashboards live
- [ ] FinOps dashboard (cost per 1M records, per agent request)
- [ ] `terraform/` fully applies dev environment end-to-end from scratch (destroy → apply round-trip tested)
- [ ] Threat model + prompt-injection defenses documented and tested (`governance/security.md`)
- [ ] `benchmarks/` complete for pipeline, DQ, ML, Cortex, agents, infra
- **Acceptance criteria:** `terraform destroy && terraform apply` on `environments/dev` succeeds unattended; Grafana shows live data from a real pipeline run; README production-readiness table reflects reality.

---

## What comes after Sprint 16

See [IMPROVEMENTS_AND_RESEARCH.md](IMPROVEMENTS_AND_RESEARCH.md) for a prioritized backlog beyond the MVP scope: hosted public demo, data contracts/CDC, DR strategy, SLA/SLO dashboard, Databricks Metric Views ↔ Genie deep integration, and cost-guardrails automation.

### Sprint 17 — market-requirements gap closure (tributario.txt + add2.txt addendum, 2026-08-21)

Not a core-scope sprint — closes concrete gaps surfaced by a second round of job-market
requirements. See [IMPROVEMENTS_AND_RESEARCH.md §5](IMPROVEMENTS_AND_RESEARCH.md#5-integração-dos-requisitos-de-tributariotxt--complemento-de-add2txt-agosto2026)
for the full gap analysis and rationale; status tracked live in [BUILD_LOG.md](BUILD_LOG.md).

- [x] `k8s/` — Kubernetes manifests (Deployment/Service) for `api/`, `mcp/server/`, `dashboard/`, validated with `kubectl apply --dry-run=client` (no cluster required — a live cluster was not available in this environment; see `k8s/README.md` for the manual YAML-schema sanity check run instead, and the honest record of the `kubectl` attempt)
- [x] `agents/a2a/` — Agent2Agent (A2A) protocol layer (AgentCard discovery + `tasks/send`) wrapping the existing agents, testable end-to-end locally, no external credentials needed
- [x] `agents/llm_gateway/` — AWS Bedrock provider adapter, same documented-stub pattern as the existing providers (works once real AWS credentials are configured)
- [x] `docs/decisions/ADR-014-hexagonal-architecture.md` — formalizes the Ports & Adapters pattern already implicit in `mcp/tools/`/`api/`
- **Acceptance criteria:** all four items runnable/testable locally without any new external credential; anything that *does* need a credential (AWS Bedrock, live A2A calls to a real second party) is stubbed exactly like the existing LLM Gateway providers, never silently skipped.

### Sprint 18 — Hybrid Search + reranker + CRAG + prompt registry + eval gate (audit gap closure, outubro/2026) ✅

Not a core-scope sprint — closes six of the eight gaps `Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt` §2 ("AGENTIC AI / RAG / LLMOPS") lists for this project. The remaining two ("executar uma trilha cloud real" and "Google ADK adapter") are explicitly out of scope — real cloud costs money and needs a user decision, ADK is a separate work package. See [IMPROVEMENTS_AND_RESEARCH.md §6](IMPROVEMENTS_AND_RESEARCH.md#6-gaps-de-auditoria_portfolio_skills_stacks_repos_certificacoestxt-2-agentic-ai--rag--llmops--outubro2026) and [ADR-026](docs/decisions/ADR-026-hybrid-search-reranker-crag.md).

- [x] `rag/retrieval/hybrid_search.py` — Hybrid Search (BM25 via `rank_bm25` + dense via the existing `vector_store.py`), fused by Reciprocal Rank Fusion
- [x] `rag/retrieval/reranker.py` — real cross-encoder reranker (`cross-encoder/ms-marco-MiniLM-L-6-v2`) over the Hybrid Search candidate pool
- [x] `rag/retrieval/crag.py` — Corrective RAG as a LangGraph graph (grade → correct/rewrite-and-retry/broaden-and-retry), same framework/style as `agents/orchestrator/customer_intelligence_agent.py`
- [x] `rag/evaluation/hybrid_rerank_eval.py` + `rag/evaluation/crag_eval.py` — real measured hit_rate@k per stage and CRAG correction_rate, extending `precision_at_k.py`/`golden_questions.py`
- [x] `agents/prompt_registry/` — versioned prompt registry with non-destructive rollback; `mcp/prompts/enterprise_analytics.py` migrated off hardcoded template constants
- [x] `rag/evaluation/eval_gate.py` + `rag-eval-gate` job in `.github/workflows/ci.yml` — CI fails if a RAG quality metric regresses below its measured threshold
- **Acceptance criteria:** every new metric is a real measurement against this project's own 24-chunk policy corpus (not an invented/aspirational number — see the honest findings in ADR-026, e.g. hybrid-alone regressing to 0.9333 vs. dense-only's 1.0 on this small corpus before reranking recovers it); the CI eval gate actually fails when a threshold is crossed (verified with `tests/rag/test_eval_gate.py`'s monkeypatched regressions), not just when everything passes.

### Sprint 19 — MDM Governance: steward, review queue, merge/unmerge, remediation (audit gap closure, outubro/2026) ✅

Not a core-scope sprint — closes `Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt` §8 ("DATA GOVERNANCE / MDM"): Data Owner/Steward, review queue, merge/unmerge, match confidence, false merge/split metrics, survivorship per attribute, Golden Record history, glossary/catalog/lineage, remediation workflow. Built as a new `mdm/governance/` package on top of the existing Entity Resolution + Golden Record pipeline (Sprints 4-5) — the pipeline itself was extended, not rewritten. See [IMPROVEMENTS_AND_RESEARCH.md §7](IMPROVEMENTS_AND_RESEARCH.md#7-gaps-de-auditoria_portfolio_skills_stacks_repos_certificacoestxt-8-data-governance--mdm--outubro2026) and [CHANGELOG.md 2.9.0](CHANGELOG.md).

- [x] `mdm/governance/stewardship.py` — Data Owner/Steward assignment per domain/attribute, with full ownership-change history
- [x] `mdm/governance/review_queue.py` — a real, persistent pending/approved/rejected review queue for HUMAN_REVIEW-band candidate pairs
- [x] `mdm/governance/merge_ops.py` — reversible merge/unmerge with a stored before/after snapshot (unmerge reconstructs exact prior state, verified by round-trip test); `match_confidence` promoted to a first-class golden-record field
- [x] `mdm/governance/metrics.py` — false-merge-rate / false-split-rate, measured against the real ground truth and the real, already-materialized pipeline output (507 multi-member clusters, 14 contaminated → 2.76% false merge rate; 495 true multi-record entities, 0 split → 0.00% false split rate)
- [x] `mdm/governance/survivorship_config.py` — per-attribute-configurable survivorship strategy (YAML), including a new multi-source `source_priority` strategy; `mdm/golden_record/build.py::build_golden_records()` gained a backward-compatible optional `rules=` parameter
- [x] `mdm/governance/remediation.py` — open/apply/close a remediation case against a golden-record field, tracked in the same `golden_record_history` audit trail as merges/unmerges
- [x] `mdm/governance/catalog.py` + `glossary.yaml` — in-code, versioned MDM/governance glossary, queryable (not only readable as static Markdown)
- [x] `mdm/governance/db.py`'s `lineage_events` table — automatic lineage over every governance operation above (who changed what, when, via which operation)
- **Acceptance criteria:** every mutating operation is backed by real SQLite state (`data/mdm/governance.db`, gitignored like the pipeline's own parquet outputs) and a real test exercising it with no mocks of the core logic; `unmerge()` is verified to restore the exact prior golden-record state, not an approximation; false-merge/split rates are measured against the real `crm_customers_ground_truth.csv` and the real `data/mdm/clusters.parquet`, not invented numbers.

### Sprint 20 — Data contracts, CDC, lineage, schema registry, feature store, benchmark (audit gap closure, outubro/2026) ✅

Not a core-scope sprint — closes most of `Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt` §3
("DATA ENGINEERING / LAKEHOUSE"): data contracts, CDC, OpenLineage-shaped lineage, schema evolution, feature
store, benchmark de custo/performance. Out of scope, by design: "executar uma trilha cloud real" (costs
money / user decision) and "incremental dbt" / "SCD2 no Gold" (not implemented this round — depth over
breadth on 5 real items beat shallow coverage of 8; GX/Soda was already real since Sprint 3, not reworked).
See [CHANGELOG.md 2.10.0](CHANGELOG.md).

- [x] `data_quality/contracts/` — declarative per-dataset contract (schema + SLA + owner, `definitions/*.yaml`) validated against the real Silver DataFrame; `validate_or_raise()` raises `ContractViolationError` on any `breaking` violation, a new unexpected column is only a `warning`
- [x] `ingestion/cdc/capture.py` — real snapshot-diff CDC: per-row stable hash of non-key columns, diff by key against the previous snapshot (insert/update/delete), append-only changelog, overwritten "last known state" snapshot — a row with an identical hash produces no changelog entry at all (what makes it incremental)
- [x] `lakehouse/lineage/emitter.py` — OpenLineage-spec-shaped events (producer/job/run/inputs/outputs + facets), persisted locally (SQLite for querying + append-only JSONL holding the exact payload a real OpenLineage HTTP backend would receive); honest caveat documented: no `openlineage-python` lib, no real backend wired up yet
- [x] `lakehouse/schema_registry/registry.py` — real schema evolution: `enforce_schema` no longer hard-crashes on a missing/retyped column; it diffs against the last registered version, records the drift in `schema_evolution_events`, and lets the caller degrade gracefully (default-fill, keep new column, log type change)
- [x] `ml/feature_store/store.py` — minimal SQLite feature store with point-in-time-correct lookups (`feature_values` append-only; `get_features(..., as_of=T)` resolves the greatest `event_timestamp <= T`, never the latest row) — the actual leakage guarantee a training-label point-in-time join needs, with a dedicated leakage test
- [x] `benchmarks/run_pipeline_benchmark.py` — real (no-mock) measurement of a full Bronze→Silver→DQ run: 8.537s, 92,500 rows, 10,835.6 records/s, 1.13% failure rate (1,045/92,500 quarantined by real DQ rules); cost estimate is a documented extrapolation from Azure Databricks' public list price, not an invented number — `benchmarks/pipeline.md`'s table is filled with real numbers instead of empty cells
- **Acceptance criteria:** every new number in `benchmarks/pipeline.md` comes from an actual measured run, not a guess; a contract violation actually raises and is caught by a test, not just logged; `schema_registry` is proven not to crash the pipeline on a missing/retyped column where `enforce_schema` used to; the feature store's point-in-time lookup is proven not to leak a future value via a dedicated test. `pytest`: 134 passed, 1 skipped (same pre-existing Databricks/Snowflake skip).

### Sprint 21 — Modernização Teradata → Databricks (`migration/teradata`, outubro/2026) 🟡

Incorpora a PoC Lakebridge ao Argus (ADR-027). Detalhe de estado (implementado × testado × planejado) em
[migration/README.md](migration/README.md) e [docs/migration/EVIDENCE.md](docs/migration/EVIDENCE.md).

- [x] Contrato tipado, manifestos, CDC por `commit_seq` + watermark, gaps/checkpoint/audit, quarentena/drift
- [x] Engines SQLite + Spark/Delta (59 testes verdes no container Spark 3.5.3 / Delta 3.2.1)
- [x] Reconciliação independente + gate de publicação da Gold; conversor SQL + assessment + CLI
- [x] Governança UC (gerador), advisor de layout, bundle Databricks, CI (escritos)
- [ ] Rodar em Databricks Runtime (bundle validate/deploy) e em Spark 4
- [ ] TPT/inventário DBC contra um Teradata real; benchmark em volume representativo
- [ ] Comparar conversão com o Lakebridge oficial; SCD1/SCD2 via AUTO CDC
- **Acceptance criteria:** nenhuma afirmação de desempenho/compatibilidade sem medição registrada no EVIDENCE.

### Sprint 22 — Governance Control Plane (Operational Data & AI Governance, novembro/2026) 🟡

Camada operacional de governança sobre contratos, qualidade e lineage existentes (ADR-028). Detalhe em
[governance/control_plane/README.md](governance/control_plane/README.md) e [docs/governance/AUDITORIA_REUSO.md](docs/governance/AUDITORIA_REUSO.md).

- [x] Auditoria de reuso (5 categorias) antes de codar; catálogo local com Owner/Steward/classificação e pendências
- [x] RBAC verificável + ciclo de vida de acessos + auditoria com hash encadeado (agentes nunca aprovam)
- [x] Qualidade/SLA/incidentes, lineage com impacto, FinOps sintético, inventário de IA, KPIs, dashboard (7 páginas)
- [x] Cenário financeiro sintético de 13 passos com relatório reproduzível; 121 testes; CI `governance.yml`
- [ ] Executar `UnityCatalogProvider` e `OpenMetadataProvider` contra um workspace/servidor reais
- [ ] Aplicar `rbac.yaml` via IaC e medir o enforcement real; corrigir o excesso do Terraform (ver `terraform-diff`)
- [ ] Adaptador de billing real (Databricks `system.billing`) quando houver ambiente autorizado
- **Acceptance criteria:** governança funcionando de ponta a ponta localmente, sem custo, com evidência reproduzível; nada
  declarado como executado em nuvem sem execução comprovada.

### Sprint 23 — Próxima etapa: executar o que hoje só está codificado ⏳ Planejada

Fecha as pendências declaradas nas Sprints 21 e 22 (nada aqui foi executado ainda):

- [ ] Primeira execução dos workflows `governance.yml` e `migration.yml` no GitHub Actions
- [ ] `UnityCatalogProvider`/`OpenMetadataProvider` contra ambientes reais; enforcement real de RBAC via IaC (corrigir o excesso do `terraform-diff`)
- [ ] Adaptador de billing real (Databricks `system.billing`)
- [ ] Zerar os 23 achados pré-existentes do `ruff check .` (`make lint` global verde)
- [ ] Migração Teradata em Databricks Runtime/Spark 4 com `bundle validate/deploy` e volume representativo
- [ ] `.gitattributes` padronizando LF
- **Acceptance criteria:** cada item só vira ✅ com execução comprovada e registrada em `docs/migration/EVIDENCE.md` ou no relatório de governança.
