# Changelog

This file tracks the evolution of the **specification** (this repo's docs/architecture) through its design iterations, and will track **implementation** releases the same way once code lands, following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) conventions (`Added / Changed / Deprecated / Removed / Fixed / Security`).

## [Unreleased]
In progress: 3 new notebooks (`07_rag_document_intelligence`, `08_agents_mcp_a2a_demo`, `09_terraform_snowflake_databricks_walkthrough`) and the Streamlit `dashboard/` (6 pages, all reading real data at runtime — no hardcoded metrics). Tracked live in [BUILD_LOG.md](BUILD_LOG.md) — that file is the source of truth for exact status between releases.

---

## [2.12.0] — 2026-11-04 — Governance Control Plane (Operational Data & AI Governance)

Camada operacional de governança sobre o que o Argus já tinha (ADR-028; auditoria de reuso em
`docs/governance/AUDITORIA_REUSO.md`). Nenhum módulo anterior foi reescrito; `lakehouse/run_pipeline.py` não mudou.

### Added
- **`governance/control_plane/`**: catálogo operacional (descoberta automática de 16 ativos, Owner/Steward/classificação,
  estados `GOVERNED`/`PENDING`/`UNOWNED`), provedores `Local` (padrão), `UnityCatalog` e `OpenMetadata` (opcionais, somente leitura).
- RBAC deny by default com 7 papéis, contexto de autenticação assinado (HMAC), ciclo de vida de acessos (solicitação,
  aprovação no escopo do ativo, concessão com expiração, revogação, revisão, privilégios excessivos, segregação de funções);
  agentes herdam a interseção com o humano e nunca aprovam/revogam/alteram política ou catálogo.
- Auditoria com correlation ID, redação de segredos/CPF/e-mail e **hash encadeado** (`audit-verify`).
- Qualidade operacional sobre o validador existente (completude, unicidade, freshness, SLI/SLO) e incidentes
  `DETECTED → CLOSED` com reabertura documentada e escalonamento; ingestão do `dq_report.json` do pipeline.
- Lineage consultável (indexador sobre os eventos OpenLineage + contratos; arestas observed/declared/unknown) e análise de
  impacto de mudança de coluna (`likely`/`possible`), com processos, Data Products e sistemas de IA afetados.
- FinOps/showback sintético com custo observado × estimado × compartilhado × não alocado e reconciliação exata.
- Inventário de IA (preditiva/generativa), validação contra o catálogo, aprovação exclusiva de humanos, adaptador por contrato.
- 13 KPIs com numerador/denominador/janela/origem (`N/A` sem dados); 7 páginas no dashboard Streamlit existente.
- Relatório Terraform × intenção (`terraform-diff`), CLI `argus-gov`, cenário integrado de 13 passos e relatório de auditoria
  reproduzível (`governance/control_plane/reports/`), workflow `governance.yml`, alvos `make governance-*`.
- Extras de dependência `dashboard` (`streamlit`, `duckdb`, antes não declarados) e `governance-unity` (`databricks-sdk`).

### Fixed
- `mcp/resources/catalog.py`: o módulo não era importável fora do servidor MCP (import de `FastMCP` sombreado pelo pacote local
  `mcp/`) e devolvia "catálogo vazio válido" sem conexão; agora usa o provedor Unity e informa `status` explícito.
- Fim de linha: arquivos editados na v2.11.0 (`CHANGELOG.md`, `pyproject.toml`, módulos de `migration/`) haviam sido gravados com
  CRLF por engano (diffs inflados); restaurados para LF, o padrão do repositório.

### Verificado
- `pytest tests/governance`: 121 passed. Suíte completa: 306 passed, 9 skipped (1 pré-existente + 8 de Spark opt-in).
- Terraform do Databricks **declara** `SELECT` no catálogo inteiro para `data-analysts` (a documentação diz só Gold).

### Não verificado
- Unity Catalog, Snowflake e OpenMetadata reais; enforcement real de RBAC no cloud; billing real; CI do workflow no GitHub.

---

## [2.11.0] — 2026-10-21 — Domínio de modernização Teradata → Databricks (`migration/teradata`)

Incorpora e corrige a "Lakebridge Migration PoC" como domínio do Argus (ADR-027; avaliação em
`docs/migration/AVALIACAO_POC.md`). Evidências e limites em `docs/migration/EVIDENCE.md`.

### Added
- Contrato tipado (DECIMAL/TIMESTAMP/NULL/domínio), quarentena, drift; manifestos com sha256 e watermark.
- CDC ordenado por `commit_seq` + snapshot watermark, detecção de gaps, checkpoint, audit trail.
- Engines SQLite (referência) e Spark/Delta (MERGE) com testes de paridade; Docker Spark 3.5.3/Delta 3.2.1.
- Reconciliação independente (hash por chave, checksum, KPIs) e gate de publicação da Gold versionada.
- Conversor SQL (splitter, regras, type mapping, guarda contra saídas erradas do SQLGlot) e assessment
  com ondas/estimativa e relatórios JSON/CSV/HTML; CLI `argus-migrate`.
- Governança Unity Catalog (gerador), advisor de layout, bundle Databricks (não implantado), CI e benchmark local.

### Verificado
- 59 testes passando no container com Spark/Delta reais (51 offline + 8 Spark).

### Não verificado
- Teradata/TPT reais, workspace Databricks, Spark 4, benchmark em volume representativo.

---

## [2.10.0] — 2026-10-06 — Data contracts, CDC, lineage (OpenLineage-shaped), schema registry, feature store, benchmark

Fecha a maior parte da seção "3) DATA ENGINEERING / LAKEHOUSE" de
`Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt`: "Airflow real, OpenLineage,
GX/Soda real, data contracts, CDC, schema evolution, incremental dbt, SCD2, feature
store, benchmark de custo/performance e principalmente deploy real de uma trilha." —
"deploy real de uma trilha" fica de fora (decisão de custo/infra do usuário), assim
como "incremental dbt"/"SCD2 no Gold" (não implementados nesta rodada — priorizou-se
qualidade e completude de 5 itens reais sobre cobertura superficial de 8; GX/Soda já
estava real desde o Sprint 3, não foi retrabalhado).

### Added
- **`data_quality/contracts/`** — contrato declarativo por dataset Silver
  (`definitions/*.yaml`: schema + SLA + owner) validado contra o DataFrame real.
  `validator.py::validate_or_raise()` levanta `ContractViolationError` em qualquer
  violação `breaking` (coluna faltando, mudança incompatível de tipo, SLA quebrado) —
  quebra de contrato é falha visível, não silenciosa; coluna nova inesperada é só
  `warning` (postura forward-compatible, consistente com o schema registry).
- **`ingestion/cdc/capture.py`** — CDC real por snapshot-diff: hash estável das colunas
  não-chave por linha, diff contra o snapshot anterior por chave
  (insert/update/delete), changelog append-only (nunca sobrescrito), snapshot novo
  sobrescrito (representa só o último estado conhecido). Incremental de verdade: linha
  com hash idêntico não gera entrada de changelog.
- **`lakehouse/lineage/emitter.py`** — eventos no formato do spec OpenLineage
  (producer/job/run/inputs/outputs com facets), persistidos localmente: SQLite
  (`data/lakehouse/lineage.db`) para consulta + JSONL append-only
  (`data/lakehouse/lineage/events.jsonl`) com o payload exato que um backend
  OpenLineage HTTP real receberia. Limitação documentada no próprio docstring: não usa
  a lib `openlineage-python` nem um backend real hoje.
- **`lakehouse/schema_registry/registry.py`** — schema evolution real: antes,
  `lakehouse/silver/common.py::enforce_schema` dava `raise ValueError` na primeira
  coluna faltando/tipo mudado, derrubando o pipeline inteiro. Agora o registry detecta o
  drift (diff contra a última versão registrada), grava a versão nova +
  `schema_evolution_events` (histórico consultável) e deixa o caller decidir como
  degradar (default-fill coluna faltando, manter coluna nova, logar mudança de tipo) em
  vez de crashar. `lakehouse/run_pipeline.py` e os módulos `lakehouse/silver/*.py`
  foram ajustados para usar o registry.
- **`ml/feature_store/store.py`** — feature store mínimo com SQLite, point-in-time
  correto: `feature_values` é append-only (nunca UPDATE in-place), e
  `get_features(..., as_of=T)` resolve por `(entity, feature)` a linha com o maior
  `event_timestamp <= T` — nunca a mais recente globalmente. É exatamente a garantia
  contra leakage que um join point-in-time contra labels de treino precisa; testado em
  `tests/ml/test_feature_store.py` com um teste de leakage dedicado.
- **`benchmarks/run_pipeline_benchmark.py`** — mede de verdade (sem mock) um run
  completo Bronze→Silver→DQ via `lakehouse.run_pipeline.run()`: 8,537 s, 92.500 linhas
  (5 tabelas sintéticas), 10.835,6 registros/s, 1,13% de taxa de falha (1.045/92.500
  linhas em quarentena pelas regras de DQ reais). Estimativa de custo é extrapolação
  documentada a partir do preço público do Azure Databricks Jobs Compute
  ($0.15/DBU-hora, citado), não uma fatura real — `benchmarks/pipeline.md` tem a
  tabela preenchida com números reais em vez de linhas vazias.

### Testing
- Testes novos sem mock do comportamento central: `tests/data_quality/test_contracts.py`,
  `tests/ingestion/test_cdc.py`, `tests/lakehouse/test_lineage.py`,
  `tests/lakehouse/test_schema_evolution.py`, `tests/ml/test_feature_store.py`,
  `tests/benchmarks/test_pipeline_benchmark.py`.
- `pytest` completo: **134 passed, 1 skipped** (era 98 passed/1 skipped antes desta
  entrada — o skip é o mesmo pré-existente de `test_gold_snowflake_parity.py`,
  credenciais Databricks/Snowflake reais).

---

## [2.9.0] — 2026-10-06 — MDM Governance: steward, review queue, merge/unmerge, false-merge/split metrics

Fecha a seção "8) DATA GOVERNANCE / MDM" de
`Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt`: "Repo: Argus já é muito
forte. Melhorias: Data Owner/Steward, review queue, merge/unmerge, match confidence,
false merge/split metrics, survivorship por atributo, Golden Record history, SCD2,
glossary/catalog/lineage, remediation workflow." Implementado como um novo pacote,
`mdm/governance/`, em cima do pipeline de Entity Resolution + Golden Record existente
(`mdm/matching/`, `mdm/golden_record/`, `mdm/survivorship/`, Sprints 4-5) — nada no
pipeline em si foi reescrito, só estendido com um parâmetro opcional (ver "Changed"
abaixo).

### Added
- **`mdm/governance/db.py`** — store SQLite compartilhado (`data/mdm/governance.db`,
  já cobrido pelo `data/mdm/` no `.gitignore` — mesmo tratamento dos parquets do
  próprio pipeline). Schema com tabela de estado atual + tabela de histórico/log para
  cada conceito mutável, e uma tabela `lineage_events` única em que toda função
  mutadora deste pacote grava uma linha (quem mudou o quê, quando, via qual
  operação) — o pendant, no nível das operações de governança MDM, do lineage
  automático do Unity Catalog que `governance/lineage.md` documenta para o lado
  Databricks.
- **`mdm/governance/stewardship.py`** — Data Owner/Steward: `assign_steward()` /
  `get_current_steward()` / `get_steward_history()` por `(domain, attribute)`, com
  histórico completo de troca de ownership (nunca sobrescreve, só supersede). Dá
  implementação real ao papel `data_steward` que `governance/access_control.md` já
  descrevia só em prosa ("Approve Golden Record merges... correct survivorship
  decisions").
- **`mdm/governance/review_queue.py`** — fila real e persistente (não o snapshot
  parquet `data/mdm/human_review_queue.parquet`, que continua existindo) de pares
  HUMAN_REVIEW, com estados `pending`/`approved`/`rejected`, decisor e motivo
  registrados, e rejeição de decidir o mesmo item duas vezes.
- **`mdm/governance/merge_ops.py`** — merge/unmerge real e reversível sobre uma
  tabela `golden_records` própria (seedável a partir do `golden_record.parquet` +
  `clusters.parquet` reais via `seed_from_pipeline()`). `merge()` grava um snapshot
  JSON completo do before/after de cada registro tocado **na mesma operação**;
  `unmerge()` reconstrói o estado exato a partir desse snapshot — não é um "undo" em
  memória, é releitura de histórico durável, verificado em teste por round-trip
  (`merge → unmerge` restaura byte-a-byte os dois golden records originais).
  `match_confidence` agora é um campo de primeira classe no golden record (pior-caso
  — mínimo — entre as confianças dos merges que formaram o cluster), não só interno
  às tabelas de scoring de candidatos.
- **`mdm/governance/remediation.py`** — workflow de remediação: `open_case()` sobre
  um campo específico de um golden record, `apply_correction()` (ou `close_case()`
  sem correção), tudo registrado em `golden_record_history` com `cause_type` e
  `cause_id` rastreáveis — a causa de cada mudança de golden record (merge, unmerge,
  remediação) é sempre auditável, não só "o valor mudou".
- **`mdm/governance/metrics.py`** — **false merge rate** e **false split rate**,
  medidos de verdade contra `data/synthetic/crm/crm_customers_ground_truth.csv`,
  distintos da precisão/recall em nível de par que
  `mdm/entity_resolution/evaluation/evaluate.py` já reportava: false merge é a
  fração de clusters preditos multi-membro que misturam >1 entidade real (um
  cluster contaminado conta 1, não N pares falso-positivos); false split é a fração
  de entidades reais multi-registro cujos membros ficaram espalhados em >1 cluster
  predito.
  - **Medido contra o output real do pipeline** (`data/mdm/clusters.parquet`, já
    materializado de uma sessão anterior, 10.384 linhas): **507 clusters
    multi-membro preditos, 14 contaminados → false merge rate = 2,76%**; **495
    entidades reais multi-registro, 0 espalhadas → false split rate = 0,00%**.
    Consistente com o `mdm/README.md` já existente (precisão 0,9687 / recall 1,0 em
    nível de par) — zero false split bate com recall 1,0 (nenhum falso negativo), e
    as 14 contaminações de cluster explicam uma fração dos 16 pares falso-positivos
    relatados (um cluster contaminado de N membros gera até N-1 pares
    falso-positivos de uma só vez).
- **`mdm/governance/survivorship_config.py`** — torna a estratégia de survivorship
  configurável por campo (YAML, `survivorship_config.yaml`) em vez de só hardcoded
  em `mdm/survivorship/rules.py`. O default reproduz exatamente o comportamento
  hardcoded atual (testado: mesma decisão, campo a campo, para as mesmas entradas).
  Nova estratégia `source_priority`, genuinamente multi-fonte — estruturalmente
  impossível de exercitar contra o dataset real (CRM-only, ver
  `mdm/survivorship/rules.py`'s docstring), mas testada contra um fixture sintético
  multi-fonte e pronta para o dia em que uma segunda fonte existir (a prioridade
  `CRM > Olist > Marketing` que DATA_MODEL.md §4 já documenta, comentada no YAML,
  pronta para ativar).
  - **Mudança mínima e não-destrutiva em `mdm/golden_record/build.py`**:
    `build_golden_records()` ganhou um parâmetro opcional `rules=` (default:
    `SURVIVORSHIP_RULES`, o dict hardcoded de sempre) — qualquer chamada existente
    continua idêntica; só quem passa `rules=build_rules_from_config(...)`
    explicitamente usa o caminho configurável.
- **`mdm/governance/catalog.py` + `glossary.yaml`** — glossário de termos do domínio
  MDM/governança, versionado em YAML e consultável em código
  (`lookup_term()`/`search_terms()`/`list_terms()`), complementar (não substituto)
  aos catálogos estáticos já existentes `governance/data_catalog.md` e
  `governance/lineage.md` — aqueles descrevem o catálogo Unity
  Catalog/Snowflake/Purview; este é o glossário de negócio da camada MDM
  especificamente (golden record, match confidence, false merge/split,
  data steward, etc.), pensado para ser lido por um dashboard/agent tool, não só por
  um humano abrindo um `.md`.

### Changed
- **`mdm/golden_record/build.py::build_golden_records()`** — novo parâmetro opcional
  `rules: dict | None = None` (default preserva o comportamento exato de antes).

### Testes
59 novos testes coletados em `tests/mdm/` (criado nesta sessão, sem `__init__.py` —
mesma convenção de todo `tests/*` existente), zero mocks do comportamento central
(SQLite `:memory:` real, snapshots JSON reais, fixtures `pd.Series` reais):
- `test_stewardship.py` (6), `test_review_queue.py` (9 funções, 12 casos — uma é
  parametrizada), `test_merge_unmerge.py` (11), `test_remediation.py` (8),
  `test_metrics_false_merge_split.py` (8, incluindo 1 teste de integração que roda
  contra o `clusters.parquet` real e pula graciosamente se esse arquivo não existir —
  mesma convenção de `tests/data/test_gold_snowflake_parity.py`),
  `test_survivorship_config.py` (7), `test_catalog_glossary.py` (7).

**Bugs reais achados pelos próprios testes durante a escrita** (não hipotéticos):
1. Um primeiro rascunho do teste `test_false_merge_and_false_split_are_independent_axes`
   afirmava `false_split_rate == 1.0` num cenário com duas entidades reais
   multi-registro (`(a,b)` e `(x,y)`), das quais só uma (`(x,y)`) foi de fato
   espalhada — o valor correto medido pela própria função é `0.5`. O teste (não a
   função) estava errado; corrigido após a primeira rodada falhar.
2. `glossary.yaml` tinha três referências cruzadas (`related:`) para termos que não
   existiam (`source_record`, `crm_customer_id`, e inicialmente `review_queue`) —
   capturado pelo teste `test_every_related_term_reference_resolves`, que existe
   exatamente para isso. Corrigido adicionando o termo `review_queue` que faltava e
   removendo as duas referências que não correspondiam a nenhum termo real.

Suite completa (`pytest -q`): **98 passed, 1 skipped** (baseline conhecido antes desta
mudança era 39 passed / 1 skipped — 98 = 39 + 59 novos; o skip é o mesmo
pré-existente de `test_gold_snowflake_parity.py`, que exige credenciais
Databricks/Snowflake reais). Nada que já passava quebrou.

### Docs atualizados
`mdm/README.md` (árvore + seção "Governance layer"), `ROADMAP.md` (Sprint 19, novo),
`IMPROVEMENTS_AND_RESEARCH.md` §7 (novo), `BUILD_LOG.md`.

---

## [2.8.0] — 2026-10-06 — Hybrid Search + reranker + CRAG + prompt registry + eval gate no CI

Fecha 6 dos 8 gaps de `Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt` §2 ("AGENTIC AI
/ RAG / LLMOPS"). Os outros dois ("trilha cloud real" e "Google ADK adapter") ficam
deliberadamente fora de escopo — ver [ADR-026](docs/decisions/ADR-026-hybrid-search-reranker-crag.md).

### Added
- **`rag/retrieval/hybrid_search.py`** — Hybrid Search: BM25 (`rank_bm25.BM25Okapi`, via
  `BM25Index`) + dense (`vector_store.py`, já existente) fundidos por **Reciprocal Rank Fusion**
  (Cormack et al. 2009). `HybridSearcher.search()` sobre-busca de cada sinal (`dense_k`/`bm25_k`)
  antes de fundir, prática padrão de RRF. `build_hybrid_searcher()` reaproveita
  `rag.embeddings.ingest.ingest_documents` (agora com `return_records=True` opcional, retorno
  tipado via `@overload`) em vez de reimplementar parsing/embedding.
  - **Achado honesto**: medido no corpus de 24 chunks deste projeto, hybrid sozinho (0,9333
    hit_rate@3) regride vs. dense-only (1,0) — o reranking seguinte recupera para 1,0. Documentado
    em `hybrid_rerank_eval_results.json`, não escondido.
  - **Limitação documentada**: `BM25Index` não tem filtro de metadado (`rank_bm25` não tem conceito
    de metadado) — só o lado dense respeita `where`. Isso deu ao Hybrid Search uma robustez
    incidental contra filtro de metadado errado, confirmada no eval do CRAG abaixo.
- **`rag/retrieval/reranker.py`** — `CrossEncoderReranker`, cross-encoder real
  (`cross-encoder/ms-marco-MiniLM-L-6-v2`, ~67M params, CPU). Lazy-load do modelo (só na primeira
  chamada sem `scorer` injetado), mesmo padrão de `LocalEmbedder`.
- **`rag/retrieval/crag.py`** — Corrective RAG: grafo **LangGraph** (`build_crag_graph`,
  `run_crag`) com nós `retrieve_and_rerank` → `grade_documents` → {`finalize` |
  `rewrite_query`→retry | `broaden_search`→retry}, limitado a `max_attempts` (igual
  `MAX_RETRIEVAL_ATTEMPTS` do orquestrador). Grading é heurístico sobre o score do cross-encoder
  (threshold `0.0`, o limite de decisão natural do modelo) — mesma postura "heurística agora, LLM
  depois" que `customer_intelligence_agent.py::detect_intent` já usa; `query_rewriter` é
  injetável (default: expansão de query por pseudo-relevance-feedback, sem chamada de LLM).
  Factory, não singleton de módulo — depende de `HybridSearcher`/`CrossEncoderReranker` injetados.
- **`rag/evaluation/hybrid_rerank_eval.py`** — hit_rate@3 real para dense-only (1,0), hybrid
  (0,9333) e hybrid+rerank (1,0) contra o `golden_questions.py` já existente. Métrica chamada
  `hit_rate_at_k`, não `recall_at_k`, deliberadamente — é a mesma definição de hit-rate que
  `precision_at_k.py` já usava sob um nome impreciso; não renomeado ali para não misturar com uma
  mudança não relacionada.
- **`rag/evaluation/crag_eval.py`** — correction_rate real do CRAG: injeta um filtro de
  metadado deliberadamente errado (`where={"doc_type": "privacy_policy"}`) em todas as 15
  perguntas golden e mede quantas das 12 perguntas genuinamente mal-roteadas o CRAG recupera até
  a tentativa final. Medido: **12/12 (100%)** neste corpus — com a ressalva honesta acima sobre
  quanto dessa robustez vem da limitação do `BM25Index`, não só do loop de correção.
- **`agents/prompt_registry/`** — `PromptRegistry` versionado, backend YAML
  (`agents/prompt_registry/prompts.yaml`), com `register()`/`get()`/`history()`/`rollback()`
  (rollback move só o ponteiro `current_version`, nunca deleta histórico).
  `mcp/prompts/enterprise_analytics.py` migrado: os dois templates (`ask_business_question`,
  `diagnose_data_quality`) saem de constantes de módulo hardcoded e passam a vir do registry,
  seedado com o texto idêntico como versão 1 (zero mudança de comportamento).
- **`rag/evaluation/eval_gate.py`** + job novo **`rag-eval-gate`** em
  `.github/workflows/ci.yml` — roda os três evals (precision@k, hybrid+rerank, CRAG
  correction_rate) e falha o CI (`sys.exit(1)`) se qualquer métrica cair abaixo do threshold
  medido nesta mesma versão. Job separado de `lint-and-test` (baixa 2 modelos reais —
  embedder multilingual + cross-encoder — mais lento que o resto da suíte).
- **`pyproject.toml`**: `sentence-transformers` (gap pré-existente — `embedder.py` já a
  importava sem ela estar declarada em `genai-extra`, corrigido nesta mudança) e `rank-bm25`
  adicionados a `genai-extra`.
- **26 testes novos** (sem rede/modelo real no caminho principal — scorers/searchers injetados
  via Protocol, mesmo padrão de `test_human_in_the_loop.py`):
  - `tests/rag/test_hybrid_search.py` (6) — fusão RRF, BM25 exato-termo, hybrid com sinal dense
    "errado" deliberado.
  - `tests/rag/test_reranker.py` (5, uma delas `@pytest.mark.reranker_model` com o modelo real).
  - `tests/rag/test_crag.py` (5) — grafo LangGraph real e compilado, grading/roteamento/retry
    contra um `HybridSearcher`/`CrossEncoderReranker` fake com scores programados.
  - `tests/rag/test_eval_gate.py` (5) — lógica de threshold/agregação do gate, com os três
    `evaluate_*` *mockados* deliberadamente (são as próprias chamadas de modelo/rede que o
    enunciado permite mockar; a lógica de limiar em si é real).
  - `tests/agents/test_prompt_registry.py` (9) — versionamento, rollback não-destrutivo,
    persistência em disco, erros de prompt/versão inexistente.
  - `tests/rag/test_hybrid_search.py::test_hybrid_searcher_fuses_dense_and_bm25_signals` pegou um
    bug real de teste (não de produção) durante o desenvolvimento: com `bm25_k` igual ao tamanho
    do corpus, todo documento recebe algum rank BM25 (mesmo com score ~0), diluindo o sinal que o
    teste queria isolar — corrigido estreitando `bm25_k=1` no teste, com a causa documentada
    inline.

### Changed
- **`rag/embeddings/ingest.py::ingest_documents`** — novo parâmetro `return_records: bool =
  False` (com `@overload` para tipagem correta por valor literal); comportamento padrão
  inalterado para `precision_at_k.py` e qualquer outro chamador existente.

---

## [2.7.0] — 2026-09-23 — Human-in-the-loop nativo do LangGraph (ADR-006)

### Added
- **`agents/orchestrator/customer_intelligence_agent.py`** — o gate de aprovação humana do ADR-006
  agora é nativo do LangGraph, não só do `agents/recommendation/approval_queue.py` (usado até aqui
  só por um pipeline Python simples, sem grafo). Dois nós novos (`enqueue_for_approval`,
  `require_human_approval`), duas arestas condicionais (`route_after_reason`,
  `route_after_approval`), grafo compilado com `checkpointer=InMemorySaver()`.
  - Respostas a `POLICY_QUESTION` (ex.: elegibilidade de reembolso) pausam via `interrupt()` em
    vez de responder direto — LangGraph persiste o estado pausado contra um `thread_id`.
  - A retomada (`Command(resume=...)`) nunca decide autorização pelo próprio payload de resume —
    lê o status real do item na fila (`approval_queue.py`), a mesma fila do Recommendation Agent.
    Um resume que *afirma* aprovação sem um `approve()` real anterior continua bloqueado
    (`test_resume_payload_cannot_forge_approval`).
- **`agents/a2a/server.py`** — `_handle_orchestrator` agora exige `thread_id` (usa
  `sessionId` ou `task_id`) e aceita `metadata.resume` para retomar uma tarefa pausada;
  `send_task` reporta o estado A2A `input-required` (não `completed`) quando o grafo pausa.
- 6 testes reais (`agents/orchestrator/tests/test_human_in_the_loop.py`) — sem LLM, sem rede,
  ~3s: pausa, aprovação, rejeição, forja de aprovação, e o guard da própria fila
  (`mark_executed()` recusa item nunca aprovado). Verificado também ponta a ponta via
  `TestClient` HTTP real contra `agents/a2a/server.py`.

---

## [2.6.1] — 2026-09-11 — Otimização de inferência do modelo fine-tunado

### Added
- **`ml/fine_tuning/inference_optimize.py`** — duas técnicas reais de otimização de
  inferência aplicadas sobre o modelo LoRA já treinado (não um exemplo à parte):
  - `merge_adapter` — funde o adapter LoRA nos pesos-base (`PeftModel.merge_and_unload`),
    eliminando o produto de matrizes extra do adapter a cada forward pass.
  - `quantize_dynamic_int8` — quantização dinâmica INT8 das camadas lineares
    (`torch.quantization`, stdlib), reduzindo o footprint de memória para deploy sem GPU.
- **Medido de verdade** (RTX 3060 Ti): adapter separado 5,51 tok/s (946 MB) → fundido
  8,82 tok/s (942 MB, +60% por eliminar o overhead do adapter) → fundido+INT8/CPU
  3,77 tok/s (519 MB, -45% de memória — troca velocidade por rodar sem GPU).
- 3 testes (`ml/fine_tuning/tests/test_inference_optimize.py`, marcador `finetune`) —
  um deles pegou um bug real (forward pass em modelo quantizado exige `.float()` antes
  da quantização quando o modelo veio da GPU em bfloat16; sem isso, `RuntimeError` em
  runtime — corrigido).

---

## [2.6.0] — 2026-09-11 — LoRA / QLoRA fine-tuning (ml/fine_tuning/)

### Added
- **`ml/fine_tuning/`** — adapta `Qwen/Qwen2.5-0.5B-Instruct` (open-source, Apache-2.0) ao
  domínio de Customer Intelligence (assistente de retenção), via **LoRA** e **QLoRA**.
  - `model.py` — carrega o modelo-base, com `load_in_4bit` opcional (NF4 + double
    quantization via `bitsandbytes`, o mecanismo do QLoRA).
  - `lora_finetune.py` — loop de treino compartilhado entre LoRA e QLoRA (mascara a loss
    no prompt, só o `assistant` conta para o gradiente); salva o adapter via
    `model.save_pretrained`.
  - `qlora_finetune.py` — mesmo loop com o modelo-base em 4-bit.
  - `evaluate.py` — compara gerações do modelo base vs. base+adapter em prompts held-out.
  - `dataset.py` — 8 exemplos de instrução no domínio de churn/retenção/políticas.
- **Rodado de verdade** numa RTX 3060 Ti (8GB): LoRA treina **0,22% dos parâmetros**
  (1.081.344 de 495.114.112), loss 3,51→1,66 em 13,0s; QLoRA mesmo resultado sobre o
  modelo em 4-bit, loss 3,62→1,78 em 24,2s. Adapters salvos e recarregáveis via
  `PeftModel.from_pretrained` (verificado em teste).
- `notebooks/lora_qlora_finetuning.ipynb` — walkthrough completo com curva de loss e
  comparação qualitativa.
- 2 testes (`ml/fine_tuning/tests/test_lora_finetune.py`, marcador `finetune`, gated por
  `RUN_FINETUNE=1` — baixam o modelo-base e treinam de verdade, não rodam no CI padrão).
- `docs/decisions/ADR-025-lora-qlora-fine-tuning.md`.
- `pyproject.toml`: novo extra `fine-tuning` (`torch`, `transformers`, `peft`,
  `accelerate`, `bitsandbytes`).

---

## [2.4.0] — 2026-09-10 — Enterprise v2.1: gRPC · Outbox · CQRS read models · Data Mesh contracts · CI

Torna concretos (com testes reais) itens antes marcados 🗺️/🚧 na Capability Status table
— tudo sem custo de nuvem.

### Added
- **gRPC no inference-service** (ADR-021): `proto/inference.proto` + stubs gerados +
  `interfaces/grpc_server.py` (`InferenceService.Predict` / `Health`). Reusa o mesmo
  composition root da porta REST. Teste garante que REST e gRPC devolvem score idêntico.
  `make proto` regenera os stubs.
- **Transactional Outbox** (ADR-022): `infrastructure/outbox.py` — `SqliteOutbox` +
  `OutboxEventPublisher` (port `EventPublisher`) + `relay()` idempotente. Teste de
  recuperação pós-crash: cada evento é publicado exatamente uma vez mesmo com falha entre
  publish e ack.
- **Read models CQRS** (ADR-022, RFC-002): `platform/read_models/churn_read_model.py` —
  `ChurnReadModel` materializa `customer_360` + `churn_kpis` em SQLite a partir de
  `model.prediction.created` / `customer.updated`. Teste de **equivalência replay ↔
  incremental** (propriedade central de event-sourcing).
- **Data Mesh — Data Product contracts** (RFC-001): `data-platform/data-products/{customer-360,
  churn-scores,revenue,risk}/contract.yaml` (schema versionado · SLA · quality rules ·
  lineage · política de acesso) + `validate.py` (roda no CI) + testes (contratos válidos +
  validador pega campo faltante / quality rule em coluna inexistente).
- **`KafkaBus`/`RabbitBus.consume_batch()`** — consumo não-bloqueante, viabiliza testes de
  integração reais.
- **`services/inference-service/tests/test_integration.py`** — `@pytest.mark.integration`
  (Kafka/RabbitMQ reais): roundtrip publish→consume e fluxo predição→outbox→relay→Kafka.
  Skipa sem `RUN_INTEGRATION=1` + broker acessível.
- **`docker-compose.enterprise.yml`** (Redpanda + RabbitMQ + Postgres) + alvos no
  `Makefile` (`up-enterprise`, `test-enterprise`, `test-integration`, `proto`).
- **`.github/workflows/enterprise-v2.yml`** — job `unit` (pytest + behave + node) + job
  `integration` com brokers reais como `services` do runner.

### Changed
- `inference-service`: 13 → **20 testes** (gRPC + outbox).
- README: Capability Status table atualizada (gRPC · Outbox · CQRS · Data Mesh · CI = ✅);
  `v2.1` na linha de evolução de versões.

---

## [2.5.0] — 2026-09-10 — Enterprise v2.1: validado contra infra real

Os itens da v2.1 antes marcados "✅ em CI / 🚧 local" ou "🗺️ skeleton" foram exercitados
contra ferramentas de verdade (localmente, sem custo de nuvem).

### Changed
- **Kafka/RabbitMQ com broker real → ✅ testado.** `docker compose -f
  docker-compose.enterprise.yml up` (Redpanda + RabbitMQ + Postgres) e
  `RUN_INTEGRATION=1 pytest -m integration` passou: roundtrip Kafka, roundtrip RabbitMQ e o
  fluxo completo predição → outbox (SQLite) → relay → Kafka.
- **`services/customer-service` (Java) → ✅ compila e testa.** `mvn verify` com JDK 17
  (Temurin): **5 testes JUnit** verdes (`CustomerAggregateTest`). Adicionado o **Maven
  wrapper** (`./mvnw`) e o job `java-customer-service` no workflow `enterprise-v2.yml`
  (`actions/setup-java`).
- `KafkaBus`/`RabbitBus` ganharam `consume_batch()` (consumo não-bloqueante) — o que
  viabilizou os testes de integração.
- **`apps/web-shell` (Angular) → ✅ builda.** Trocado o skeleton por um **workspace
  Angular 18 real** (shell de navegação + 4 áreas como lazy components). `ng build`
  production passa: bundle do shell + 1 lazy chunk por área. `package-lock.json`
  versionado; job `web-shell` no `enterprise-v2.yml`. Module Federation
  (`webpack.config.js`) mantido como próximo passo.

### Fixed
- `infrastructure/outbox.py`: `SqliteOutbox` agora mantém **uma conexão persistente** — a
  versão anterior reconectava por operação, o que quebra com `:memory:` (cada conexão nova
  abre um banco vazio). Descoberto ao rodar o teste de integração `outbox → relay → Kafka`.
- `domain/EmailAddress.java`: escapes de regex inválidos em string literal Java
  (`\s` → `\\s`, `\.` → `\\.`). Descoberto ao compilar de verdade com `javac` 17.

---

## [2.3.0] — 2026-09-10 — Enterprise architecture layer (v2)

Additive layer (ADR-016): the Azure/Databricks/Snowflake data pipeline is unchanged. Adds
the software-architecture / system-design dimension, using Customer Intelligence as the
business domain. Nothing is claimed as done before it exists — see the Capability Status
table in the README (✅ / 🚧 / 🗺️).

### Added
- **`services/inference-service/`** (Python / FastAPI) — DDD/hexagonal service (domain /
  application / infrastructure / interfaces) implementing **Strategy** (Linear / GBDT-xgboost /
  LLM prediction strategies), **Factory** (`ModelFactory` resolving `ModelId` → strategy,
  cached), **Adapter** (`OpenAIAdapter` / `BedrockAdapter` / `LocalHeuristicAdapter` behind
  one `LLMProviderPort`) and **Ports & Adapters**. Emits `PredictionMade` domain event.
  13 tests (`pytest`), FastAPI app runs with `uvicorn`. `xgboost` optional (degrades to
  linear strategy).
- **`platform/messaging/`** — `MessageBus` abstraction: `InMemoryBus` (sync, dev/test),
  `KafkaBus` (`kafka-python`), `RabbitBus` (`pika`). `SchemaRegistry` + `ValidatingBus`
  validate every publish against per-topic JSON Schemas (`schemas/customer.updated`,
  `model.prediction.created`, `model.drift.detected`). Runnable `demo.py` (customer.updated
  fan-out → prediction → dashboard). 5 tests.
- **`ml-platform/adversarial-evaluation/`** — production **robustness gate** for MLOps
  (RFC-002). `evaluate_gate(report, thresholds)` decides model promotion from a ThemisAI
  `run_security_assessment` report; depends only on a structural protocol
  (`SecurityReportLike`), not on the Themis package. 5 tests.
- **`tests/bdd/`** — BDD with **behave** (Gherkin PT-BR): churn scoring → retention event.
  2 scenarios, 8 steps, green.
- **`docs/system-design/`** — 15 docs: `00-overview` … `14-trade-offs` (requirements,
  capacity estimation, HLD, data model, API design, EDA, scalability, HA, consistency,
  caching, security, observability, DR, trade-offs).
- **`docs/decisions/ADR-016..ADR-024`** — enterprise architecture layer; polyglot Java/Python;
  microservices decomposition (DDD); Kafka vs RabbitMQ; database-per-service; REST/GraphQL/gRPC;
  eventual consistency; EKS + Istio; GitOps with Argo CD. Total: **24 ADRs**.
- **`docs/rfc/`** — RFC-001 (Data Mesh), RFC-002 (ML Platform).
- **`docs/c4/`** — C4 model (context / container / component) in Mermaid.
- **`docs/standards/`** — coding, API design, observability standards.
- **`terraform/modules/aws/`** — `network` (VPC + multi-AZ subnets), `eks`, `msk`
  (Kafka, `min.insync.replicas=2`), `observability` (AMP + log group) + `environments/dev-aws`
  composition. `terraform fmt` passes. 🗺️ reference (no `apply`).
- **`services/customer-service/`** (Java / Spring Boot 3) — 🗺️ skeleton: valid `pom.xml`,
  full DDD layout, `Customer` aggregate + value objects + domain events + ports + use case +
  REST controller + in-memory adapters, `CustomerAggregateTest` (JUnit 5). Not compiled here
  (no JDK 17/Maven in the environment).
- **`platform/service-mesh/istio/`** — 🗺️ reference manifests: `PeerAuthentication` (mTLS
  STRICT), `DestinationRule` (circuit breaker, subsets), `VirtualService` (timeout, retry,
  90/10 canary).
- **`apps/web-shell/`** — 🗺️ skeleton: Angular 18 + `@angular-architects/module-federation`
  config for a host + 4 microfrontends. `ng build` not run here.

### Changed
- `README.md` — new "Arquitetura Enterprise (v2)" section with the Capability Status table;
  repository-structure and documentation sections updated for the new dirs.
- `README.md` intro — Argus now also framed as a software-architecture / system-design
  reference, with Customer Intelligence as the demonstration domain.

---

## [2.0.0] — 2026-08-14 — First real implementation pass (Lakehouse, MDM, ML)

Moves the project from pure specification to real, executable code with real (not simulated)
metrics, run end-to-end against the local synthetic dataset (Olist not available in this
environment — everything degrades gracefully per ADR-009/ADR-010). Full detail and reproduction
commands in [BUILD_LOG.md](BUILD_LOG.md).

### Added
- `lakehouse/bronze/`, `lakehouse/silver/`, `lakehouse/run_pipeline.py` — pandas-primary Bronze→Silver pipeline (PySpark documented as an equivalent alternative path, not required).
- `data_quality/expectations/`, `data_quality/validators/` — self-contained rule engine (10 rule types) + quarantine mechanism, verified end-to-end (referential-integrity cascades). **Overall platform DQ score: 99.83%.**
- `mdm/matching/{deterministic,fuzzy,ml_model}.py`, `mdm/survivorship/`, `mdm/golden_record/`, `mdm/entity_resolution/` — three-tier entity resolution. **Recall 1.0000, Precision 0.9687, F1 0.9841** vs. ground truth. Notable finding: Faker `pt_BR` email collisions make email-only matching unreliable at this scale — `deterministic.py` adjusted to never auto-merge on email alone.
- `graph/networkx/`, `graph/algorithms/` — customer relationship graph; `graph/queries/duplicate_clusters.md` documents a real over-clustering finding (naive connected-components produces false-positive clusters from coincidental email matches).
- `ml/features/`, `ml/churn/`, `ml/explainability/`, `ml/segmentation/` — RFM/engagement/support features; 3-model churn comparison (**Logistic Regression champion, ROC-AUC 0.882**) registered in MLflow; SHAP explanations for 3 concrete customers; 5-segment KMeans (balanced, 6%-28.4% spread, no collapse).
- `notebooks/01-06` — all 6 notebooks executed end-to-end for the first time (previously 0 baked outputs); notebooks 01 and 06 reworked to run without the Olist dataset (synthetic-only fallback path).
- `BUILD_LOG.md` — new living build log, source of truth for in-progress work across sessions (protects against lost context on session interruptions, which happened twice during this build).

### Changed
- `lakehouse/README.md`, `data_quality/README.md`, `mdm/README.md`, `graph/README.md`, `ml/README.md` — corrected to describe the actual implemented architecture (previous text described a PySpark/GX-only setup that didn't match what was actually buildable/reasonable locally) and to add real "Results" sections.

### Known incidents (see BUILD_LOG.md for full detail)
- An initial attempt to run 6 work-packages in parallel failed immediately (account session concurrency limit) before any files were written — no data lost, just retried sequentially.
- The Semantic Layer work-package (dbt/Snowflake-local/Power BI) failed silently twice (no files, no notification) across a Claude Code process interruption — retried a third time, split into smaller pieces, tracked live in BUILD_LOG.md.

---

## [2.2.0] — 2026-08-21 — Kubernetes, A2A protocol, AWS Bedrock provider, Hexagonal Architecture

Closes the gap analysis from `tributario.txt` (Controladoria/Reforma Tributária posting + embedded "Python + AI Agents + AWS" posting) plus an add2.txt addendum on AI model-type taxonomy — same "every tool solves one named problem" discipline as [§4](IMPROVEMENTS_AND_RESEARCH.md#4-integração-dos-requisitos-do-add2txt-mercado-de-trabalho). Full gap analysis in [IMPROVEMENTS_AND_RESEARCH.md §5](IMPROVEMENTS_AND_RESEARCH.md#5-integração-dos-requisitos-de-tributariotxt--complemento-de-add2txt-agosto2026).

### Added
- `k8s/` — Kubernetes Deployments/Services + Dockerfiles for `api/`, `mcp/server/`, `dashboard/`. No live cluster available here — structural validity confirmed via a Python/PyYAML schema sanity check (`kubectl apply --dry-run=client` itself failed on API-server discovery, no cluster configured; documented honestly in `k8s/README.md`, not hidden). Real gap: no k8s manifests existed anywhere in the project before.
- `agents/a2a/` — Agent2Agent (A2A) protocol layer (AgentCard discovery + `POST tasks/send` JSON-RPC) wrapping the 4 existing agents, never reimplementing them. **Verified live**: booted the server, queried `/agents` + `/.well-known/agent.json`, and called `tasks/send` against all 4 agents — all returned `"state":"completed"` with real output (the recommendation agent enqueued a genuine `PENDING` item in `approval_queue.py`). Real gap: agents previously only talked to each other via direct Python calls/LangGraph, never a standardized inter-agent protocol.
- `agents/llm_gateway/` — `_complete_bedrock()` adapter added to `router.py`, same documented-stub pattern as the existing Azure OpenAI/OpenAI/Gemini/DeepSeek adapters; `bedrock-claude-3-5-sonnet` added to `models.yaml` as a selectable, non-default provider.
- `docs/decisions/ADR-014-hexagonal-architecture.md` — formalizes the Ports & Adapters pattern already implicit in `mcp/tools/`/`api/services/`/`agents/a2a/` wrapping the `mdm/`/`ml/`/`graph/`/`data_quality/` domain core — verified the dependency direction by reading the actual adapter code, not asserted from memory.
- `IMPROVEMENTS_AND_RESEARCH.md §5` — full gap analysis table for both new requirement sources.

### Explicitly not added
- No synthetic tax/fiscal domain dataset — the project's e-commerce/customer-intelligence dataset was judged more valuable to keep coherent than force-fitting an unrelated tax domain; the governance/LGPD/traceability discipline already demonstrated is what a fiscal/regulatory-context job posting actually evaluates, not a toy tax dataset.

---

## [2.1.0] — 2026-08-21 — Semantic Layer (dbt + Snowflake-local + Power BI), RAG completion, API, Terraform validation

Completes the Warehouse/Semantics/BI layer and the GenAI-consumption layer end to end, plus formally validates the entire pre-existing Terraform module tree. This work-package (originally scoped as one piece) was lost twice to a hung/silently-dying background agent before landing in three smaller, verified pieces — see BUILD_LOG.md for the incident log.

### Added
- `snowflake/ddl/`, `snowflake/local_runner.py` — DuckDB-based local stand-in for the Snowflake warehouse `terraform/modules/snowflake/` provisions; `run_metric()`/`run_all_metrics()` computes every semantic-dictionary metric that's derivable without Olist order data. **Real values**: Revenue R$ 15,515,805.42, AOV R$ 1,751.79, Churn Rate 0.5308, Repeat Rate 0.4033, CLV avg R$ 990.26. Orders/Delivery SLA/NPS explicitly `SKIPPED` with a documented reason, never faked.
- `snowflake/views/`, `snowflake/semantic_views/` — real Snowflake Semantic View DDL (ADR-005), explicitly labeled as not executed (no live account).
- `dbt/models/{staging,intermediate,marts}/`, `dbt/models/marts/_metrics.yml`, `dbt/tests/` — dbt/MetricFlow implementation of the same metrics, structurally correct (not executed — no pip install risk taken after two prior hangs).
- `powerbi/semantic_model/`, `powerbi/dax/measures.md`, `powerbi/dashboard/page_specs.md` — Power BI TMDL semantic model, DAX measures cross-checked against `local_runner.py`'s exact SQL logic, and the page-by-page dashboard blueprint later used to build `dashboard/`. **Metric-parity check passed**: Revenue/AOV/Churn Rate/Repeat Rate/CLV match exactly across all three implementations (dbt, Snowflake Semantic View, DAX) — the literal claim of ADR-005 ("one metric, one definition"), verified, not assumed.
- `rag/parsing/`, `rag/embeddings/` — orchestration glue over the pre-existing `rag/local_stack/`. `rag/evaluation/` — golden Q&A set + retrieval precision@k. **Real result: precision@3 = 1.0** (15/15, target was ≥0.8).
- `api/` — real FastAPI app (`/health`, `/customer/{id}`, `/customer/score`, `/customer/duplicates`, `/metrics`). **Verified live**: booted the server and curled all 4 non-trivial endpoints with real responses (real customer record, 1,016 real duplicate candidate pairs, real platform metrics matching `local_runner.py`).
- `docs/runbooks/slo.md` — SLO targets per layer (Sprint 16 gap).

### Verified (no code changes, validation only)
- **20/20 Terraform modules** — `terraform validate` passed on 16 (Azure ×8, Databricks ×5, Snowflake databases/roles/warehouse ×3), the remaining 4 Snowflake modules (schemas/grants/stages/semantic) validated via manual variable/output cross-reference after the environment's network connectivity dropped mid-run (DNS stopped resolving even for google.com/github.com — an environment issue, not a Terraform config issue). Zero configuration errors found by either method. `terraform/environments/dev/main.tf` wiring confirmed complete, no orphaned modules.

### Fixed
- `CHANGELOG.md` version ordering — a prior edit numbered this line of work "1.2.0" *after* "2.0.0" had already shipped, which broke semver ordering; renumbered to 2.1.0/2.2.0.

---

## [1.1.0] — 2026-08-10 — add2.txt requirements integration

Integrates a set of additional job-market requirements (`add2.txt`) into the existing architecture, following the same "every tool solves one named problem" discipline as the rest of the platform — see [IMPROVEMENTS_AND_RESEARCH.md §4](IMPROVEMENTS_AND_RESEARCH.md) for the full mapping and rationale.

### Added
- `rag/local_stack/` — local-first RAG stack: Crawl4AI (`crawler.py`, web ingestion), Docling (`document_parser.py`, complex document parsing), ChromaDB/FAISS (`vector_store.py`, local vector store) — the local-dev equivalent of Snowflake `AI_PARSE_DOCUMENT`/`AI_EMBED`/Cortex Search, per [ADR-011](docs/decisions/ADR-011-local-rag-stack.md).
- `agents/llm_gateway/` — multi-model LLM router (`router.py`'s `complete(prompt, task_type)` + `models.yaml` registry) across Azure OpenAI, OpenAI, Gemini, and DeepSeek, per [ADR-012](docs/decisions/ADR-012-llm-gateway-multimodel.md).
- `agents/memory/` — short-term (`short_term.py`, per conversation thread) and long-term (`long_term.py`, per customer, vector-store-backed, traceable) agent memory, per [ADR-013](docs/decisions/ADR-013-agent-memory.md).
- `agents/knowledge_ingestion/agent.py` — the **Knowledge Ingestion Agent**, built with **Agno** (not LangGraph), autonomously choosing Crawl4AI vs. Docling vs. a static read per knowledge source — deliberately a different framework and a different responsibility from the existing LangGraph-based `agents/orchestrator/`, not a duplicate.
- `ml/reinforcement/next_best_action.py` — an epsilon-greedy contextual bandit for next-best-action selection, explicitly labeled an extension (not core MVP scope), sharing `agents/recommendation/recommendation_agent.py`'s action set and gated by the same human-in-the-loop approval queue (ADR-006).
- `versioning/experimentation_pipeline.md` — names the experiment→version→publish lifecycle discipline explicitly, extending beyond ML models to LLM provider/model comparisons and RAG backend comparisons.
- `docs/decisions/ADR-011-local-rag-stack.md`, `ADR-012-llm-gateway-multimodel.md`, `ADR-013-agent-memory.md`.

### Changed
- `pyproject.toml` — added `[project.optional-dependencies].genai-extra` (crawl4ai, docling, chromadb, faiss-cpu, agno, google-genai).
- `README.md` §4 — added Agno, LLM Gateway, Crawl4AI, Docling, ChromaDB, FAISS to the tech stack list.
- `ARCHITECTURE.md` §3 — added tech stack rationale rows for Crawl4AI, Docling, ChromaDB/FAISS, LLM Gateway, and Agno. §14 — added "Local-first alternative (Crawl4AI + Docling + ChromaDB/FAISS)" subsection. §15 — added "LLM Gateway, agent memory, and the Knowledge Ingestion Agent (Agno)" subsection.
- `ROADMAP.md` — extended Sprint 12 and Sprint 14 checklists in place with the new modules; no sprint renumbering.
- `IMPROVEMENTS_AND_RESEARCH.md` — added §4, including August 2026 research on Crawl4AI, Agno, Docling, and ChromaDB maturity (stars, release recency, maintenance status).
- `rag/README.md` — added a one-line cross-link to `local_stack/` as the local-dev alternative.

---

## [1.0.0] — 2026-08-10 — Consolidated flagship specification

The specification produced by consolidating all prior design conversations (`rascunho.md`) into a coherent, non-redundant, research-verified architecture and repository skeleton.

### Added
- `README.md` / `README-pt.md` — bilingual project pitch and index.
- `ARCHITECTURE.md` — full 15-layer reference architecture with Mermaid diagrams and an explicit tool-by-tool rationale table (§3), replacing the three separate, overlapping diagrams from v0.1–v0.3.
- `ROADMAP.md` — the informal "Sprint 1..15" list from v0.3 rewritten as 16 sprints with explicit **acceptance criteria** per sprint (v0.3 listed sprint names only, no definition of done).
- `DATA_MODEL.md` — dataset download instructions (Kaggle link + working `download.py`), full schema reference, dimensional model ERD, and the Golden Record **survivorship rule table** (not present in any prior version).
- Working synthetic-data generators (`data/synthetic/generators/`) with deterministic seeding and a machine-checkable **ground truth** file for MDM benchmarking — v0.1–v0.3 only described this conceptually, never specified it as testable.
- `docs/decisions/ADR-*.md` — formalized Architecture Decision Records for the choices that were argued informally across the three conversations (cloud strategy, Lakehouse-vs-Warehouse split, semantic layer strategy, MCP strategy, Terraform provider strategy).
- `IMPROVEMENTS_AND_RESEARCH.md` — gap analysis against the original design + August 2026 research on every Preview/Beta feature referenced.
- **New layer not present in any prior draft:** AI security / prompt-injection defense (`governance/security.md`, §16 of ARCHITECTURE.md), driven by Snowflake's Cortex AI Guardrails reaching GA in May 2026.
- **New semantic layer option:** Databricks Unity Catalog Metric Views (GA April 2026) — didn't exist yet when the original design was written; now documented as a third implementation alongside dbt/MetricFlow and Snowflake Semantic Views (ARCHITECTURE.md §11).

### Changed
- **Databricks Managed MCP / Genie MCP status**: upgraded from "experimental / Beta" (as assumed in v0.3) to **production-like — reached General Availability in early 2026**, confirmed via research (see IMPROVEMENTS_AND_RESEARCH.md). This changes its position in the production-readiness table.
- **Snowflake Cortex Agents & Semantic Views status**: upgraded from "Preview" (v0.3 assumption) to **GA since November 2025** (Agents) and **March 2026** (Semantic Views standard SQL querying). The architecture now treats the Cortex layer as core, not an optional extension.
- **Power BI MCP status**: confirmed still **Public Preview** as of mid-2026 (v0.3's caution was correct) — kept as an explicitly experimental integration, not a core dependency.
- Repository structure: merged three slightly different, overlapping folder trees (v0.1, v0.2, v0.3) into the single tree in ARCHITECTURE.md §20, removing duplicated/renamed folders (e.g. v0.1's `snowflake/monitoring/` folded into `monitoring/`; v0.2's flat `terraform/azure|aws|modules` restructured into v0.3's `environments/`+`modules/` pattern, which is the one kept).
- Snowflake Terraform provider guidance: original drafts referenced only `Snowflake-Labs/snowflake`; this version documents the emerging `snowflakedb/snowflake` provider and a resource-by-resource fallback strategy (ADR-008), since the ecosystem shifted between v0.3 and this consolidation.

### Fixed
- Removed duplicated/contradictory content that existed across the three design conversations (e.g., the MCP tool list was specified three times with slightly different tool names; the repository tree was specified three times with drift between versions).

---

## [0.3.0] — design conversation, third iteration (superseded)
*(historical — preserved verbatim in `rascunho.md` lines ~3829–5395)*

- Added Snowflake as a first-class, non-optional component (previously "enterprise extension, not core").
- Added Terraform as a first-class component across three providers (azurerm, databricks, Snowflake-Labs).
- Introduced the "4 planes" architecture split: Azure (foundation) / Databricks (Lakehouse) / Snowflake (Warehouse+AI serving) / MCP (agentic interface).
- Added Cortex Analyst evaluation methodology (verified-queries-style regression testing).
- Added AWS portability table (documented, not duplicated).
- Added FinOps cost-tracking dashboard concept.
- Added production-readiness table (Production-like / Experimental / Prototype).

## [0.2.0] — design conversation, second iteration (superseded)
*(historical — preserved verbatim in `rascunho.md` lines ~589–2044)*

- Renamed project from generic "Data Intelligence Platform (Cortex Ready)" to "Enterprise Customer Intelligence Lakehouse."
- Anchored the project on a real dataset (Olist Brazilian E-Commerce) instead of a fully synthetic one.
- Added Databricks Medallion architecture (Bronze/Silver/Gold) with Unity Catalog.
- Added Power BI as the primary BI layer, plus Databricks Genie and Power BI MCP.
- Added MLflow, SHAP, dimensional modeling (fact/dim), dbt.
- Added the RAG/document-intelligence concept (policy PDFs).
- Requested and incorporated: Azure as primary cloud (user has AWS experience, wanted Azure added), Power BI kept, Databricks MCP added.

## [0.1.0] — design conversation, first iteration (superseded)
*(historical — preserved verbatim in `rascunho.md` lines ~1–588)*

- Original concept: "Data Intelligence Platform (Cortex Ready)" — generic multi-source customer MDM platform.
- Established the core problem statement (fragmented customer data → duplicates, inconsistent metrics, unreliable AI).
- Established the 12-stage conceptual pipeline: Raw → Quality → Standardization → Entity Resolution → Relationship Graph → Feature Store → ML → Semantic Layer → Cortex → AI Agent → Recommendation Agent → Monitoring Agent.
- Established the Databricks/PySpark/Airflow/Great Expectations/Neo4j/LangGraph/FastAPI/Terraform/Docker/GitHub Actions/Prometheus/Grafana tool list (largely carried forward).
