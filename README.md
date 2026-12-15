# 🦉 Argus — plataforma de Dados & IA para Customer Intelligence, de ponta a ponta

### Python · Databricks · Snowflake · dbt · MLflow · LangGraph · Agno · MCP · RAG (Hybrid Search + CRAG) · Kubernetes · Terraform

[![ci](https://github.com/Yuri-Fernando/Argus/actions/workflows/ci.yml/badge.svg)](https://github.com/Yuri-Fernando/Argus/actions/workflows/ci.yml)
![tests](https://img.shields.io/badge/pytest-306%20passed%20%2F%209%20skipped-0a8a0a)
![mdm](https://img.shields.io/badge/MDM%20false--merge-2.76%25-2a78d6)
![pipeline](https://img.shields.io/badge/pipeline-10.835%20rec%2Fs-c8742a)
![migration](https://img.shields.io/badge/migration%20(Spark%2FDelta%20real)-59%20passed-0a8a0a)
![governance](https://img.shields.io/badge/governance%20control%20plane-121%20passed-0a8a0a)
![versão](https://img.shields.io/badge/vers%C3%A3o-v2.12.0-4a5563) ![license](https://img.shields.io/badge/license-MIT-4a5563)

🇺🇸 Read in English: [README-en.md](README-en.md)

---

## Status

🟡 **Em desenvolvimento** — pipeline completo e funcional em ambiente local, com 306 testes passando
(`pytest`, 9 pulados) e CI verde. Deploy em nuvem real (Azure, Databricks, Snowflake, Power BI) ainda não foi
executado — por decisão deliberada de não gerar custo de nuvem sem aprovação explícita do usuário.

**Novo na v2.12.0:** camada **Operational Data & AI Governance** (`governance/control_plane/`): catálogo com Owner/Steward,
RBAC com ciclo de vida de acessos, SLAs e incidentes de qualidade, lineage com análise de impacto, FinOps sintético,
inventário de IA, KPIs, auditoria com hash encadeado e 7 páginas no dashboard — 121 testes, 100% offline e sem custo.
Ver [seção dedicada](#️-operational-data--ai-governance-v2120).

**v2.11.0:** domínio `migration/teradata/` de modernização Teradata → Databricks (contrato de dados,
CDC por posição de commit, reconciliação com gate, conversor SQL, assessment e CLI), com 59 testes
passando em container com Spark/Delta reais. Teradata e workspace Databricks reais **não** foram
usados. Ver [seção dedicada](#-modernização-de-data-warehouse-legado-teradata--databricks-v2110).

Plataforma full-stack de Dados & IA para Customer Intelligence corporativo, cobrindo de ponta a ponta
as competências técnicas mais recorrentes em vagas de Engenharia de Dados, Governança/MDM, MLOps e
Engenharia de IA (LLMs, agentes, RAG, MCP). O projeto é inspirado em requisitos reais de mercado, mas
não representa nenhuma empresa específica — é uma plataforma simulada, construída como peça de
portfólio.

A partir da **v2 (arquitetura enterprise)**, o Argus também é usado como **referência de arquitetura
de software e system design corporativo**: DDD com bounded contexts, microsserviços poliglotas
(Java/Spring + Python/FastAPI), arquitetura orientada a eventos (Kafka + RabbitMQ), service mesh,
ADRs/RFCs e documentação explícita de system design. Nada é anunciado como pronto antes de existir —
cada capacidade tem status ✅ / 🚧 / 🗺️ (ver tabela em [Arquitetura Enterprise](#arquitetura-enterprise-v2)).

---

## Descrição / Contexto

Empresas de médio e grande porte costumam manter dados de clientes espalhados por sistemas
independentes — loja online, CRM, marketing, atendimento, pagamentos — cada um com sua própria
definição de quem é o cliente. O resultado típico é cadastros duplicados, métricas inconsistentes
entre times, ausência de um critério confiável para identificar churn ou clientes de alto valor, e
agentes de IA respondendo perguntas sem uma base de dados confiável para se apoiar.

O Argus resolve esse problema de ponta a ponta: unifica as fontes em um **Golden Record** governado,
expõe métricas consistentes através de um semantic layer replicado em três implementações, e
disponibiliza esse dado tanto para humanos (Power BI) quanto para agentes de IA (LangGraph, Agno,
MCP), sempre com aprovação humana para qualquer ação de impacto sobre o cliente. Cada componente do
projeto resolve um problema técnico específico e nomeado — a inclusão de uma ferramenta nunca é
decidida apenas por ela constar em uma lista de tecnologias desejadas.

### Por que Argus

Na mitologia grega, Argos Panoptes — "o que tudo vê" — era um gigante com cem olhos, designado por
Hera para vigiar Io. Sua característica definidora era nunca dormir por completo: enquanto parte dos
olhos descansava, os demais permaneciam abertos, garantindo vigilância contínua sem um único ponto
cego.

O nome reflete o princípio central da arquitetura: qualidade de dado, integridade de matching (MDM),
drift de modelo, ações de agentes e conformidade fiscal são monitorados em paralelo, por processos
automatizados e contínuos — não por verificação manual pontual. Ao final do mito, Hera transfere os
cem olhos de Argos para a cauda do pavão; a vigilância, uma vez estabelecida, permanece visível na
estrutura do sistema.

---

## 🧭 Origem do Projeto

O Argus nasceu como especificação consolidada (v1.0.0, agosto/2026) a partir de três rodadas de
conversas de design (o texto bruto dessas conversas ficou como material de trabalho local, não versionado), e evoluiu desde então em duas frentes
recorrentes:

1. **Implementação real** sobre a especificação — cada sprint do `ROADMAP.md` só vira ✅ quando tem
   código executado e métrica medida, nunca por "parece pronto".
2. **Auditorias de portfólio periódicas** contra requisitos reais de vagas de mercado
   (descrições de vagas usadas como insumo, mantidas fora do repositório, e a auditoria `Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt`) — cada
   gap encontrado numa auditoria gera um sprint novo, nunca um sprint é inflado para "parecer" cobrir
   mais do que cobre. As três rodadas mais recentes (outubro/2026) fecharam, nessa ordem: RAG avançado
   (Hybrid Search + reranker + CRAG + prompt registry + eval gate de CI — Sprint 18), governança de MDM
   (steward, review queue, merge/unmerge, remediação — Sprint 19) e engenharia de dados avançada
   (contratos de dado, CDC, lineage, schema registry, feature store, benchmark — Sprint 20). Ver
   `CHANGELOG.md` e `ROADMAP.md` para o detalhamento completo de cada rodada.

---

## 🎯 Objetivo

- Consolidar cadastros de cliente fragmentados em um Golden Record único, através de Entity
  Resolution determinístico, probabilístico e por ML;
- Garantir qualidade de dado mensurável e rastreável, com quarentena real de registros que violam
  regras de negócio e **contratos de dado declarativos** que tornam quebra de schema/SLA uma falha
  visível, não silenciosa;
- Expor métricas governadas através de três implementações de semantic layer (dbt/MetricFlow,
  Databricks Unity Catalog Metric Views, Snowflake Semantic Views), com paridade testada entre elas;
- Treinar, avaliar e explicar modelos de Machine Learning (churn, segmentação, próxima-melhor-ação)
  com rastreabilidade completa via MLflow e um **feature store point-in-time correto**, sem leakage;
- Construir agentes de IA (LangGraph e Agno) que consultam esse dado governado através de MCP (Model
  Context Protocol), com aprovação humana obrigatória para decisões consequentes;
- Implementar RAG de ponta: Hybrid Search (BM25 + dense) + reranker + Corrective RAG, com prompts
  versionados e um **eval gate no CI** que falha o build se a qualidade de recuperação regredir — em
  duas variantes de infraestrutura (Snowflake Cortex Search na nuvem e uma stack local-first);
- Governar o próprio processo de MDM (data steward, fila de revisão, merge/unmerge reversível,
  métricas de false-merge/false-split), não só o pipeline de matching;
- Sustentar tudo isso com a disciplina de engenharia correspondente: IaC (Terraform e Kubernetes),
  CI/CD, CDC, lineage, schema registry, observabilidade, governança e segurança de IA generativa.

---

## 🏗️ Arquitetura

```text
Fontes de dados (Olist real + CRM/Marketing/Suporte/Web/Financeiro/Fiscal sintéticos + documentos)
   │
   ▼
Ingestão (Azure Data Factory / Event Hubs) ──► CDC (snapshot-diff) ──► Lineage (OpenLineage-shaped)
   │
   ▼
Azure Data Lake Storage Gen2  (landing → raw → bronze → silver → gold)
   │
   ▼
Azure Databricks Lakehouse  (Delta Lake · PySpark · Unity Catalog · MLflow)
   │
   ├──► Data Quality (engine próprio, 10 tipos de regra + quarentena) + Data Contracts (schema/SLA)
   ├──► Schema Registry (evolução sem crash) + Feature Store (SQLite, point-in-time)
   ├──► MDM / Entity Resolution → Golden Record → Governança (steward · review queue · merge/unmerge)
   └──► Camada Gold (modelo dimensional)
              │
              ▼
        Snowflake (Enterprise DWH)
              │
   ┌──────────┴──────────┐
   ▼                      ▼
Semantic Layer         Snowflake Cortex
(dbt/MetricFlow ·      (Analyst · Search ·
UC Metric Views ·       Agents · AI Functions)
Snowflake Semantic
Views)
   │                      │
   ▼                      ▼
Power BI              Camada MCP / Agentic AI
                       (Hybrid Search + reranker + CRAG · Prompt Registry ·
                        Customer · Data Quality · Recommendation · Monitoring ·
                        Knowledge Ingestion · Fiscal)
                              │
                              ▼
                     Aprovação humana obrigatória
                     para toda ação consequente
```

Diagrama completo (Mermaid), detalhamento camada a camada e o racional de cada ferramenta:
**[ARCHITECTURE.md](ARCHITECTURE.md)**.

### Módulos novos (auditoria outubro/2026)

| Módulo | Função | Teste |
|---|---|---|
| `rag/retrieval/hybrid_search.py` | BM25 + dense fundidos por Reciprocal Rank Fusion | `tests/rag/test_hybrid_search.py` (6) |
| `rag/retrieval/reranker.py` | Cross-encoder real (`ms-marco-MiniLM-L-6-v2`) | `tests/rag/test_reranker.py` (5) |
| `rag/retrieval/crag.py` | Corrective RAG — grafo LangGraph com retry/broaden | `tests/rag/test_crag.py` (5) |
| `rag/evaluation/eval_gate.py` | Gate de qualidade de RAG no CI (`rag-eval-gate`) | `tests/rag/test_eval_gate.py` (5) |
| `agents/prompt_registry/` | Prompt registry versionado, rollback não-destrutivo | `tests/agents/test_prompt_registry.py` (9) |
| `mdm/governance/` | Steward, review queue, merge/unmerge, remediação, glossário | `tests/mdm/` (59) |
| `data_quality/contracts/` | Contrato declarativo por dataset (schema + SLA + owner) | `tests/data_quality/test_contracts.py` |
| `ingestion/cdc/capture.py` | CDC real por snapshot-diff (insert/update/delete) | `tests/ingestion/test_cdc.py` |
| `lakehouse/lineage/emitter.py` | Lineage no formato do spec OpenLineage | `tests/lakehouse/test_lineage.py` |
| `lakehouse/schema_registry/registry.py` | Schema evolution sem crashar o pipeline | `tests/lakehouse/test_schema_evolution.py` |
| `ml/feature_store/store.py` | Feature store point-in-time correto (sem leakage) | `tests/ml/test_feature_store.py` |
| `benchmarks/run_pipeline_benchmark.py` | Benchmark real de throughput do pipeline | `tests/benchmarks/test_pipeline_benchmark.py` |

### Databricks e Snowflake

As duas plataformas não são redundantes — cada uma responde por uma camada distinta:

| Camada | Responsabilidade |
|---|---|
| Azure Data Lake (ADLS Gen2) | Armazenamento bruto, barato e durável — landing zone |
| Azure Databricks | Lakehouse: ingestão, ETL/ELT, PySpark, Delta Lake, Bronze/Silver/Gold, MDM, feature engineering, treino de modelos, MLflow |
| Snowflake | Enterprise Data Warehouse: modelo dimensional governado, Semantic Views, Cortex (Analyst/Search/Agents/AI Functions) como camada de serving de IA |
| Power BI | BI corporativo tradicional para consumo humano |
| MCP e agentes | Interface agentic — o mesmo dado governado, consultado em linguagem natural por agentes de IA |

Análise completa do trade-off: [`docs/decisions/ADR-002-lakehouse-vs-warehouse.md`](docs/decisions/ADR-002-lakehouse-vs-warehouse.md).

---

## ⚙️ Funcionamento

1. **Ingestão** — dataset real (Olist, aproximadamente 100 mil pedidos) combinado a seis geradores
   sintéticos determinísticos (CRM, Marketing, Suporte, Web Events, Financeiro, Fiscal/Tributário),
   cada um injetando problemas de dado controlados e nomeados. O CDC (`ingestion/cdc/capture.py`)
   captura inserts/updates/deletes por diff de snapshot, e cada execução emite eventos de lineage no
   formato OpenLineage.
2. **Bronze → Silver** — padronização, cast de tipos, deduplicação estrutural e validação contra
   **contratos de dado declarativos** (`data_quality/contracts/`); drift de schema é tratado pelo
   **schema registry** (versiona, loga, degrada) em vez de derrubar o pipeline.
3. **Data Quality** — engine próprio em pandas com dez tipos de regra fechados, quarentena de linhas
   que violam regras críticas e relatório em JSON/Markdown.
4. **MDM / Entity Resolution** — matching determinístico, fuzzy (Jaro-Winkler) e por ML, com
   sobrevivência de campo (survivorship) auditável e benchmark contra ground truth conhecido. A
   camada de **governança** (`mdm/governance/`) adiciona steward, fila de revisão humana,
   merge/unmerge reversível, métricas de false-merge/false-split e um glossário versionado.
5. **Gold / Semantic Layer** — modelo dimensional consumido por três implementações de semantic layer
   em paralelo, com teste automatizado de paridade de métrica entre elas; features materializadas num
   **feature store** com lookup point-in-time correto.
6. **Machine Learning** — features de RFM, engajamento e suporte alimentando um modelo de churn
   (comparação entre três algoritmos, campeão registrado no MLflow), segmentação por KMeans,
   próxima-melhor-ação via bandit epsilon-greedy, e explicabilidade real via SHAP.
7. **Agentes e MCP** — seis agentes consultam o dado governado através de sete grupos de ferramentas
   MCP; toda ação consequente passa por uma fila de aprovação humana; prompts vêm de um
   **prompt registry** versionado, com rollback não-destrutivo.
8. **RAG** — duas implementações paralelas (Snowflake Cortex Search na nuvem; Hybrid Search + reranker
   + Corrective RAG localmente), incluindo um pipeline de VLM para documentos escaneados. Um
   **eval gate** roda no CI e falha o build se qualquer métrica de qualidade de recuperação regredir.
9. **Benchmark e observabilidade** — `benchmarks/run_pipeline_benchmark.py` mede throughput real do
   pipeline Bronze→Silver→DQ; OpenTelemetry, Prometheus/Grafana, Unity Catalog, guardrails de IA
   generativa e conformidade com a LGPD cobrem o restante da plataforma.

---

## 🧠 Inteligência e Modelagem

| Categoria | Implementação |
|---|---|
| ML supervisionado | Comparação entre três modelos de churn (Logistic Regression, Random Forest, Gradient Boosting) — campeão: Logistic Regression, ROC-AUC 0,882, registrado no MLflow Model Registry |
| ML não supervisionado | Segmentação KMeans em cinco segmentos, com distribuição balanceada (6%–28,4%) |
| ML por reforço | Bandit epsilon-greedy para próxima-melhor-ação, sujeito à mesma fila de aprovação humana das recomendações baseadas em regra |
| Explicabilidade | SHAP aplicado ao modelo campeão já registrado, sem retreino apenas para fins de explicação |
| Feature Store | SQLite append-only; `get_features(..., as_of=T)` resolve pelo maior `event_timestamp <= T` — garantia real contra leakage em join point-in-time, testada com um teste de leakage dedicado |
| Agentes de IA | Orquestrador conversacional (LangGraph — `StateGraph`, roteamento condicional, checkpointer e `interrupt()`/`Command(resume=...)` nativos) e agente de ingestão de conhecimento (Agno, seleção autônoma de ferramenta por fonte) |
| Human-in-the-loop (ADR-006) | Gate de aprovação humana nativo do LangGraph — pausa via `interrupt()`, decide a partir do estado real da fila, nunca do payload de resume — 6 testes, incluindo tentativa de forjar aprovação |
| MCP (Model Context Protocol) | Servidor customizado com 12 ferramentas, sem lógica de negócio na camada de registro |
| A2A (Agent2Agent) | Protocolo padronizado de comunicação entre agentes, com `AgentCard` de descoberta e endpoint JSON-RPC |
| Prompt Registry | Versionado (YAML), `register()`/`get()`/`history()`/`rollback()` não-destrutivo — rollback move só o ponteiro, nunca deleta histórico |
| LLM Gateway multi-provider | Roteador único (`complete(prompt, task_type)`) para Azure OpenAI, OpenAI, DeepSeek, Gemini e AWS Bedrock, com registro de custo e latência por tipo de tarefa |
| SLM (Small Language Model) | Classificador local TF-IDF + Logistic Regression para causa-raiz de problemas de qualidade de dado — 75–80% de acurácia held-out |
| VLM (Vision-Language Model) | Pipeline real (Docling + IBM Granite-Docling-258M) para documentos escaneados — detalhes e resultado do teste em "Desenvolvimento Experimental" |
| RAG | **Hybrid Search** (BM25 + dense via Reciprocal Rank Fusion) → **cross-encoder reranker** → **Corrective RAG** (LangGraph, grade/rewrite/broaden) + Snowflake Cortex Search na nuvem |
| MDM Governance | Steward, review queue persistente, merge/unmerge reversível com snapshot before/after, false-merge-rate 2,76% / false-split-rate 0,00% medidos contra ground truth real |

---

## 🧪 Desenvolvimento Experimental

Achados reais, não plantados — cada um mudou código ou documentação, não só o resultado esperado:

1. **Hybrid Search sozinho regride vs. dense-only.** Medido no corpus de 24 chunks do projeto:
   hybrid puro tem hit_rate@3 = 0,9333 contra 1,0 do dense-only; o reranking seguinte recupera para
   1,0. Documentado em `hybrid_rerank_eval_results.json`, não escondido. Causa parcial identificada:
   `BM25Index` não tem filtro de metadado — ver ADR-026.
2. **CRAG corrige 12/12 (100%) perguntas mal-roteadas** quando um filtro de metadado deliberadamente
   errado é injetado — com a ressalva honesta de que parte dessa robustez vem da limitação do BM25,
   não só do loop de correção (ADR-026).
3. **Bug de teste (não de produção) na métrica de false-split.** Um rascunho do teste
   `test_false_merge_and_false_split_are_independent_axes` afirmava `false_split_rate == 1.0`; o valor
   correto medido pela própria função é `0.5` — o teste estava errado, corrigido após a primeira rodada
   falhar.
4. **`glossary.yaml` com referências cruzadas quebradas** — três termos (`source_record`,
   `crm_customer_id`, `review_queue`) eram citados em `related:` sem existir; capturado por
   `test_every_related_term_reference_resolves`, corrigido adicionando o termo faltante e removendo as
   referências inválidas.
5. **Pipeline VLM (Docling + Granite-Docling-258M) roda sem erro, mas com baixa qualidade de
   extração** (repetição de trechos de texto) em documentos fiscais escaneados sintéticos — o OCR
   tradicional do mesmo framework extrai o mesmo documento com alta precisão. Consistente com limitação
   conhecida de VLMs de propósito geral e pequena escala em extração de texto estruturado — avaliação
   completa em [ADR-015](docs/decisions/ADR-015-fiscal-tax-reform-extension.md).
6. **Faker `pt_BR` colide e-mails em escala** — matching só por e-mail exato gerou 0 de 505 matches
   reais contra 495/511 (97%) via telefone/document_hash; `deterministic.py` foi ajustado para nunca
   fundir automaticamente matches só-por-email.
7. **Connected-components ingênuo super-agrupa** — 865 componentes multi-cliente, 368 puramente por
   coincidência de e-mail do Faker, 0% taxa real de duplicata (`graph/queries/duplicate_clusters.md`).

---

## 🛠️ Tecnologias

| Categoria | Stack |
|---|---|
| Linguagem | Python 3.10+ |
| Ingestão / Lake | Azure Data Factory, Azure Data Lake Storage Gen2, Azure Databricks, Delta Lake, PySpark, Unity Catalog |
| Governança de dados (novo) | Data contracts (YAML + validador próprio), CDC por snapshot-diff, lineage no formato OpenLineage, schema registry com evolução sem crash |
| Data Quality | Engine próprio (pandas); Great Expectations (GX Core) documentado como alternativa |
| MDM | Jellyfish (Jaro-Winkler), scikit-learn, NetworkX, SQLite (governança: steward/review queue/merge-unmerge) |
| Warehouse / Semantic Layer | Snowflake, dbt / MetricFlow, Unity Catalog Metric Views |
| BI | Power BI, Power BI MCP |
| ML / MLOps | scikit-learn, XGBoost, SHAP, MLflow, feature store próprio (SQLite, point-in-time) |
| RAG / Retrieval | `rank-bm25` (Hybrid Search), `sentence-transformers` (cross-encoder reranker), LangGraph (Corrective RAG), ChromaDB, FAISS |
| GenAI / Agentes | LangGraph, Agno, Azure OpenAI, OpenAI, Gemini, DeepSeek, AWS Bedrock, MCP, A2A, prompt registry próprio |
| API | FastAPI, GraphQL |
| Infraestrutura | Terraform (Azure/Databricks/Snowflake), Kubernetes, Docker, GitHub Actions (CI com eval gate de RAG) |
| Observabilidade | OpenTelemetry, Prometheus, Grafana |
| Governança | Unity Catalog, Microsoft Purview, LGPD |

Racional de cada escolha de ferramenta: [ARCHITECTURE.md §3](ARCHITECTURE.md#3-tech-stack-rationale).

---

## 📊 Resultados

Métricas medidas em execução local contra os dados sintéticos e o dataset Olist, mais as três rodadas
de auditoria de outubro/2026 (Hybrid Search/CRAG, governança de MDM, engenharia de dados):

| Métrica | Valor |
|---|---|
| **Suíte de testes completa (`pytest`)** | **306 passed, 9 skipped** (1 skip pré-existente: `test_gold_snowflake_parity.py`, exige credenciais Databricks/Snowflake reais; 8 de Spark/Delta, opt-in com `RUN_DELTA_TESTS=1`) |
| Qualidade de dado — score geral da plataforma | 99,83% |
| Qualidade de dado — domínio fiscal isolado | 99,64%, com 10/10 discrepâncias injetadas corretamente quarentenadas |
| MDM / Entity Resolution (pareamento) | Recall 1,0000 · Precision 0,9687 · F1 0,9841 contra benchmark com ground truth conhecido |
| **MDM Governance — false merge rate** | **2,76%** (14 de 507 clusters multi-membro preditos contaminados, medido contra `clusters.parquet` real) |
| **MDM Governance — false split rate** | **0,00%** (0 de 495 entidades reais multi-registro espalhadas) |
| Churn (ML) | ROC-AUC 0,882 (Logistic Regression, campeão entre três modelos comparados) |
| Segmentação | 5 segmentos, sem colapso (6%–28,4%) |
| Classificador de causa-raiz (DQ) | 75% acurácia held-out, F1 macro 0,739 |
| Classificador de discrepância fiscal | 80% acurácia held-out, F1 macro 0,822 |
| **RAG — hit_rate@3** | dense-only 1,0 · hybrid (BM25+dense) 0,9333 · hybrid+rerank 1,0 (24 chunks, corpus do projeto) |
| **RAG — CRAG correction_rate** | 12/12 (100%) perguntas mal-roteadas recuperadas até a tentativa final |
| **Benchmark de pipeline** | 8,537 s · 92.500 linhas · **10.835,6 registros/s** · 1,13% taxa de falha (1.045/92.500 em quarentena) |
| Custo estimado do run acima | US$ 0,000267 (extrapolação documentada do preço público Azure Databricks Jobs Compute, $0,15/DBU-hora — não é fatura real) |
| Terraform | 20/20 módulos validados (`terraform validate`) nos ambientes dev/staging/prod |

Fontes: `CHANGELOG.md` (2.8.0–2.10.0), `benchmarks/pipeline.md`, `mdm/governance/metrics.py` contra
`data/mdm/clusters.parquet`, `hybrid_rerank_eval_results.json`, `BUILD_LOG.md`.

---

## 🚀 Aplicações

O projeto cobre, na prática, os requisitos técnicos mais recorrentes em vagas de:

- Engenharia de Dados — ETL/ELT, Lakehouse, Data Warehouse, modelagem dimensional, data contracts, CDC, lineage;
- Governança de Dados / MDM — Golden Record, stewardship, review queue, merge/unmerge, lineage, RBAC, LGPD;
- Data Science / MLOps — feature engineering, feature store, MLflow, SHAP, ciclo de vida de modelo;
- Engenharia de IA / GenAI — LLMs multi-provider, agentes autônomos, RAG avançado (hybrid search, reranking, CRAG), MCP, A2A, VLM, human-in-the-loop, eval gate de CI;
- Contextos regulados — a extensão fiscal demonstra a mesma disciplina de rastreabilidade e governança avaliada em vagas de dados fiscais e contábeis.

---

## Arquitetura Enterprise (v2)

Camada adicionada como **evolução aditiva** — o pipeline de dados Azure/Databricks/Snowflake existente
permanece intacto (ADR-016). O objetivo é demonstrar arquitetura de software distribuída usando o
domínio de negócio já modelado.

### Princípios

| Princípio | Onde | ADR |
|---|---|---|
| **Domain-Driven Design** — bounded contexts, camadas domain/application/infrastructure/interfaces | `services/` | ADR-014, ADR-018 |
| **Stack poliglota** — Java/Spring nos serviços de negócio, Python/FastAPI em Dados/ML/IA | `services/` | ADR-017 |
| **Event-Driven Architecture** — Kafka (event streaming) + RabbitMQ (work queue), papéis distintos | `platform/messaging/` | ADR-019 |
| **Database-per-service** + consistência eventual entre contexts | `services/` | ADR-020, ADR-022 |
| **REST na borda · GraphQL no BFF · gRPC interno** | `docs/system-design/05` | ADR-021 |
| **Cloud-native** — EKS + Istio (mTLS, retry, canary) + Argo CD (GitOps) | `terraform/modules/aws/`, `platform/service-mesh/` | ADR-023, ADR-024 |
| **Data Mesh** — Data Products por domínio (owner, SLA, contrato, lineage) | RFC-001 | — |
| **MLOps com gate** — robustez adversarial (ThemisAI) obrigatória antes de produção | `ml-platform/adversarial-evaluation/` | RFC-002 |

### Status das capacidades

| Capacidade | Status | Evidência |
|---|---|---|
| DDD / hexagonal (camadas) | ✅ Implementado | `services/inference-service/` (20 testes) |
| Design Patterns (Strategy · Factory · Adapter · Ports&Adapters) | ✅ Implementado | `services/inference-service/src/.../infrastructure/` |
| FastAPI (Python) — porta REST | ✅ Implementado | `inference-service` roda com `uvicorn` |
| **gRPC** (Protocol Buffers) — porta interna quente (ADR-021) | ✅ Implementado | `services/inference-service/proto/inference.proto` + `grpc_server.py`; teste garante REST e gRPC dão o mesmo score |
| **Transactional Outbox** (ADR-022) | ✅ Implementado | `infrastructure/outbox.py` (SQLite) + `relay()` idempotente; teste de recuperação pós-crash |
| Event-Driven Architecture | ✅ Implementado | `platform/messaging/` — `InMemoryBus` + demo + testes; `KafkaBus`/`RabbitBus` com `consume_batch` |
| **Kafka/RabbitMQ com broker real** | ✅ testado | `make up-enterprise` (Redpanda + RabbitMQ + Postgres via Docker) → `make test-integration` verde. Também no job `integration` do CI. |
| **Read models CQRS** (ADR-022, RFC-002) | ✅ Implementado | `platform/read_models/` — `ChurnReadModel` + teste de equivalência replay ↔ incremental |
| Schema Registry de mensageria (JSON Schema por tópico) | ✅ Implementado | `platform/messaging/schemas/` + `ValidatingBus` |
| **Data Mesh — Data Product contracts** (RFC-001) | ✅ Implementado | `data-platform/data-products/*/contract.yaml` (4 domínios) + `validate.py` + testes |
| **Data contracts de Lakehouse** (Sprint 20) | ✅ Implementado | `data_quality/contracts/` — por dataset Silver, `validate_or_raise()` |
| **CDC real** (Sprint 20) | ✅ Implementado | `ingestion/cdc/capture.py` — snapshot-diff, changelog append-only |
| **Lineage (OpenLineage-shaped)** (Sprint 20) | ✅ Implementado | `lakehouse/lineage/emitter.py` — SQLite + JSONL |
| **Schema Registry de Lakehouse** (Sprint 20) | ✅ Implementado | `lakehouse/schema_registry/registry.py` |
| **Feature Store point-in-time** (Sprint 20) | ✅ Implementado | `ml/feature_store/store.py` — teste de leakage dedicado |
| **MDM Governance** (Sprint 19) | ✅ Implementado | `mdm/governance/` — 59 testes, false-merge-rate 2,76% |
| **Hybrid Search + reranker + CRAG + prompt registry + eval gate** (Sprint 18) | ✅ Implementado | `rag/retrieval/`, `agents/prompt_registry/`, `rag/evaluation/eval_gate.py` — 26 testes, ADR-026 |
| BDD (Gherkin PT-BR) | ✅ Implementado | `tests/bdd/` — behave, 2 cenários |
| System Design docs | ✅ Implementado | `docs/system-design/00..14` |
| ADRs de arquitetura | ✅ Implementado | `docs/decisions/` — 26 ADRs no total |
| RFCs (Data Mesh, ML Platform) | ✅ Implementado | `docs/rfc/` |
| C4 model (context / container / component) | ✅ Implementado | `docs/c4/` (Mermaid) |
| Robustness gate de MLOps (integra ThemisAI) | ✅ Implementado | `ml-platform/adversarial-evaluation/` (5 testes) |
| **Fine-Tuning LoRA / QLoRA** | ✅ Implementado (rodado de verdade) | `ml/fine_tuning/` — LoRA e QLoRA sobre `Qwen2.5-0.5B-Instruct` (RTX 3060 Ti): loss 3,5→1,7 (LoRA) e 3,6→1,8 (QLoRA). ADR-025 |
| **Otimização de inferência (merge + quantização INT8)** | ✅ Implementado (medido de verdade) | `ml/fine_tuning/inference_optimize.py` — +60% tok/s (merge), -45% memória (INT8) |
| **CI da camada v2** | ✅ Implementado | `.github/workflows/enterprise-v2.yml` — jobs `unit` + `integration` |
| Terraform AWS (VPC · EKS · MSK · observability) | 🗺️ Referência | `terraform/modules/aws/` — `terraform fmt` passa; `apply` não executado |
| Java / Spring Boot (`customer-service`) | ✅ Compila e testa | `mvn verify` com JDK 17: 5 testes JUnit verdes |
| Service Mesh (Istio — mTLS, canary) | 🗺️ Referência | `platform/service-mesh/istio/` — manifests válidos, requer cluster |
| Angular (`web-shell`) | ✅ Builda | `ng build` production gera o shell + 1 lazy chunk por área |
| Argo CD / GitOps | 🗺️ Planejado | ADR-024 |

---

## 🔄 Modernização de Data Warehouse legado: Teradata → Databricks (v2.11.0)

Domínio novo, `migration/teradata/`, que adiciona ao Argus a capacidade de **modernizar um Data
Warehouse legado**: inventariar e converter SQL/BTEQ, ingerir snapshot + CDC com contrato de dados,
aplicar no Lakehouse (Bronze → Silver → Gold em Delta) e **provar a paridade com a origem antes de
publicar**. Nenhum módulo anterior do Argus foi alterado. Decisões em
[ADR-027](docs/decisions/ADR-027-teradata-modernization.md), avaliação do material de partida em
[docs/migration/AVALIACAO_POC.md](docs/migration/AVALIACAO_POC.md), evidências e limites em
[docs/migration/EVIDENCE.md](docs/migration/EVIDENCE.md), guia do domínio em
[migration/README.md](migration/README.md).

### Origem

O domínio nasceu da avaliação de uma PoC independente (simulador de snapshot/CDC, engine SQLite,
job PySpark/Delta nunca executado e um conversor SQLGlot). Em vez de criar outro repositório, a PoC foi
auditada, teve **12 defeitos** corrigidos e foi incorporada ao Argus, que já tinha contratos, CDC,
lineage e governança, mas processamento só local (pandas/Parquet) e `databricks/` vazio.

### O que foi feito (v2.11.0)

| Área | Implementação | Teste |
|---|---|---|
| **Contrato de dados** (`contracts.py`) | Schema tipado (DECIMAL/TIMESTAMP/CHAR/inteiros), NULL por operação, domínio e mínimo; sem arredondamento silencioso; drift aditivo × breaking | `test_migration_contracts.py` |
| **Manifestos** (`extraction/manifest.py`) | Linhas, bytes e sha256 por arquivo + `source_watermark` do snapshot; arquivo truncado/adulterado/ausente falha o batch antes de escrever | `test_manifest_reconciliation.py` |
| **CDC** (`model.py`, engines) | Ordem por `commit_seq` (posição de commit), não por `event_ts`; eventos já cobertos pelo snapshot não são reaplicados; tombstones; idempotência por `event_id`; colisão de payload falha o batch | `test_cdc_sqlite.py` |
| **Gaps, checkpoint, auditoria** | Detecção de buracos de sequência (`fail` ou `record`), checkpoint contíguo, chegada tardia resolve o gap, trilha `audit_log`, reconstrução da Silver a partir do Bronze | `test_cdc_sqlite.py` |
| **Quarentena** | Linha que viola o contrato vai para quarentena rastreável e é resolvida por batch corretivo posterior | `test_cdc_sqlite.py`, Spark |
| **Engine SQLite** (`engines/sqlite_engine.py`) | Referência offline: um batch = uma transação (Bronze, Silver, quarentena, gaps, checkpoint, auditoria) | todos os offline |
| **Engine Spark/Delta** (`engines/spark_engine.py`) | MERGE com guarda de sequência, mesma semântica do SQLite; marcador de commit gravado por último (Delta não tem transação multi-tabela); retry reaplica com segurança | `test_spark_delta.py` |
| **Reconciliação + gate** (`reconciliation.py`, `pipeline.py`) | Esperado calculado só dos arquivos de origem; hash sha256 por chave, diff campo a campo, checksum de tabela independente de ordem, Gold por grupo, KPIs, quarentena e gaps abertos. Gold só é publicada (versionada) se tudo passar | `test_manifest_reconciliation.py` |
| **Conversão SQL** (`sql_conversion/`) | Splitter (BTEQ, macros, procedures, literais), 31 regras de construções Teradata, mapeamento de tipos, `CREATE TABLE` → Delta DDL via AST, `COLLECT STATISTICS` → `ANALYZE TABLE`, guarda contra saídas erradas do SQLGlot | `test_sql_conversion.py` |
| **Assessment** (`assessment.py`) | Inventário por objeto, complexidade, ondas de migração, estimativa de esforço (heurística), relatórios JSON/CSV/HTML | `test_sql_conversion.py`, CLI |
| **CLI** (`cli.py`) | `argus-migrate inventory · plan · convert · validate · execute · demo` com códigos de saída 0/2/3/4 | `test_governance_and_cli.py` |
| **Governança** (`governance.py`) | Gera DDL do Unity Catalog: tags de PII, máscaras, row filter por região, grants mínimos por camada | `test_governance_and_cli.py` |
| **Otimização** (`optimization.py`) | Advisor de layout Delta (liquid clustering × partição), skew, AQE, Photon; `SparkEngine.explain()` | `test_governance_and_cli.py`, Spark |
| **Infra** | Imagem Docker Spark 3.5.3 + Delta 3.2.1, bundle Databricks, workflow `migration.yml`, alvos `make migration-*`, template TPT e inventário DBC | — |

### Achados reais (não plantados)

1. **Ordem do CDC.** A PoC ordenava por `(event_ts, event_id)`: update com o mesmo timestamp, ou com
   timestamp antigo e commit posterior, resolvia errado. Corrigido com `commit_seq`; há teste para cada caso.
2. **SQLGlot 29.0.1 erra sem lançar exceção.** `SAMPLE n` vira `TABLESAMPLE ()` (inválido), `= ANY (a, b)`
   vira uma lambda tautológica, `CAST(x AS DATE FORMAT '...')` perde o formato, `(FORMAT '..')` e `INDEX()`
   passam sem conversão. Todos são bloqueados e testados (9 padrões).
3. **Gold sobrescrita direto** deixava consumidores com agregados inconsistentes numa falha. Agora há
   `gold_staging` e publicação versionada só depois do gate.
4. **Pipeline "passava" sem origem.** Achado pelo teste da CLI: diretório sem manifestos dava sucesso vazio.
   Agora falha explicitamente.
5. **Custo do engine Delta com batches pequenos.** O demo de 4 batches (~35 eventos) levou ~220 s na
   ingestão dentro do container: é overhead de muitos jobs Spark pequenos, não volume. Está correto, mas
   não está otimizado, e isso é dito no `EVIDENCE.md`.

### Resultados medidos

| O quê | Resultado | Como foi medido |
|---|---|---|
| Testes do domínio, offline | 51 passaram, 8 pulados | `pytest tests/migration` |
| Testes do domínio, com Spark/Delta reais | **59 passaram** | `RUN_DELTA_TESTS=1` no container (Spark 3.5.3, Delta 3.2.1, `local[2]`) |
| Paridade SQLite × Delta | checksum de tabela, contadores por batch e hash do estado Silver idênticos nos 3 cenários (limpo, tardio, sujo) | `test_parity_with_sqlite` |
| Silver corrompida de propósito | gate reprova (saída 2) e a Gold anterior é preservada | `test_gate_failure_keeps_previous_gold`, `test_corruption_blocks_gold` |
| Assessment dos SQLs legados de exemplo | 17 objetos: 5 automáticos, 1 em revisão, 8 bloqueados, 3 comandos BTEQ de sessão | `argus-migrate plan` |
| Throughput do engine de referência | ~1.900 eventos/s (3 mil eventos) e ~3.800 eventos/s (30 mil) | `benchmarks/run_migration_benchmark.py`, dados sintéticos, uma máquina |

Os números de throughput são do **engine SQLite local com dados sintéticos**. Não dizem nada sobre
Teradata, TPT ou Databricks.

### Estado: implementado × executado × planejado

| Capacidade | Implementado | Executado e testado | Planejado |
|---|:-:|:-:|:-:|
| Contrato, manifesto, CDC, gaps, quarentena, reconciliação, gate | ✅ | ✅ | |
| Engine Spark/Delta | ✅ | ✅ container local | Databricks Runtime, Spark 4 |
| Conversor SQL, assessment, CLI | ✅ | ✅ | validação contra Teradata/Databricks reais |
| Governança Unity Catalog | ✅ gerador | ✅ texto e máscara | aplicar em workspace |
| Advisor de layout, `explain` | ✅ | ✅ planos | benchmark em volume representativo |
| TPT, inventário DBC | ✅ | ❌ | execução contra Teradata |
| Bundle Databricks, workflow de CI | ✅ | ❌ | `bundle validate/deploy`, primeira execução no GitHub |

### Como rodar (sem custo, tudo local)

```bash
pip install -e ".[migration]"                               # sqlglot + pyyaml
make migration-test                                         # 51 testes offline
python -m migration.teradata plan                           # assessment + ondas
python -m migration.teradata convert --schema main.legacy   # convertidos + bloqueados (exit 3)
python -m migration.teradata demo --scenario dirty          # unload sintético + DAG + gate
make migration-spark-image && make migration-spark-test     # Spark/Delta reais em Docker (59 testes)
```

---

## 🛡️ Operational Data & AI Governance (v2.12.0)

Camada operacional **Argus Governance Control Plane** (`governance/control_plane/`): transforma políticas que antes
eram só documento em controles **verificáveis** e liga peças que o Argus já tinha (contratos, qualidade, lineage,
Terraform) em uma única execução local, offline e sem custo. Nada do que existia foi reescrito: o motor de qualidade,
os contratos, o emissor OpenLineage e `lakehouse/run_pipeline.py` continuam iguais. Decisões em
[ADR-028](docs/decisions/ADR-028-governance-control-plane.md); auditoria do que já existia em
[docs/governance/AUDITORIA_REUSO.md](docs/governance/AUDITORIA_REUSO.md); guia do módulo em
[governance/control_plane/README.md](governance/control_plane/README.md).

### Origem

Uma revisão do repositório (antes de escrever código) classificou cada capacidade em implementada e testada,
parcial, apenas documentada, placeholder ou ausente. Três conclusões definiram o trabalho: (1) qualidade, contratos
e lineage já existiam e foram **reutilizados**; (2) o recurso MCP de catálogo era placeholder (devolvia catálogo vazio
fixo) e as políticas de acesso eram só Markdown; (3) faltavam ciclo de vida de acessos, incidentes, análise de impacto,
FinOps, inventário de IA e KPIs. O plano completo que guiou a evolução está descrito no ADR-028.

### O que foi feito (v2.12.0)

| Módulo | Implementação | Teste |
|---|---|---|
| **Catálogo operacional** (`catalog/`) | Descoberta automática de 16 ativos a partir dos contratos existentes (Silver + 4 Data Products + referências de lineage); Owner, Steward, responsável técnico, classificação, retenção, SLA, estado `GOVERNED`/`PENDING`/`UNOWNED`; registro, atualização autorizada, busca, filtro e validação; pendências reais reportadas | `test_gov_catalog.py` |
| **Provedores** | `LocalCatalogProvider` (padrão, offline); `UnityCatalogProvider` e `OpenMetadataProvider` (opcionais, somente leitura, paginação completa, desabilitados sem configuração; **indisponível nunca vira "catálogo vazio"**) | `test_gov_catalog.py` (cliente falso) |
| **RBAC + ciclo de vida de acessos** (`access/`) | Matriz de 7 papéis, deny by default, recurso + ação + contexto; solicitação com justificativa, prazo por classificação, aprovação no escopo do ativo, concessão com expiração, revogação, revisão periódica, privilégios excessivos, segregação de funções | `test_gov_audit_security.py`, `test_gov_access_lifecycle.py` |
| **Segurança** (`security.py`) | Contexto de autenticação assinado (HMAC) emitido no servidor; papel forjado ou contexto adulterado é rejeitado; agente herda a interseção com o humano que representa e **nunca** aprova, revoga, altera política ou catálogo | `test_gov_audit_security.py` |
| **Auditoria** (`audit.py`) | Eventos estruturados com correlation ID, redação de segredos/CPF/e-mail e **hash encadeado** (detecta adulteração, não afirma imutabilidade) | `test_gov_audit_security.py` |
| **Qualidade, SLA e incidentes** (`quality/`) | Camada sobre o validador existente: completude, unicidade, freshness, SLI/SLO com janela e denominador; incidentes `DETECTED → TRIAGED → ASSIGNED → MITIGATING → RESOLVED → CLOSED`, reabertura documentada, escalonamento; integra `dq_report.json` do pipeline | `test_gov_quality_incidents.py` |
| **Lineage e impacto** (`lineage/`) | Indexador sobre os eventos OpenLineage existentes + contratos: arestas `observed`/`declared`/`unknown` (a inferência por coluna de mesmo nome aparece só no impacto, como `likely`); upstream/downstream; impacto de mudar uma coluna (`likely` × `possible`), processos, produtos e sistemas de IA afetados; Mermaid | `test_gov_lineage_finops_ai.py` |
| **FinOps / showback** (`finops/`) | Billing sintético + contrato para fonte real; custo observado × estimado × compartilhado × não alocado; rateio proporcional; reconciliação `total = alocado + não alocado`; alertas de orçamento; oportunidades sem inventar economia | `test_gov_lineage_finops_ai.py` |
| **Inventário de IA** (`ai_inventory/`) | Sistemas preditivos e generativos com Model Card, risco, fontes de RAG, ferramentas, retenção, controles; validação contra o catálogo; aprovação **só humana**; adaptador por contrato para AegisLLM/ThemisAI/RiskCredit | `test_gov_lineage_finops_ai.py` |
| **KPIs e dashboard** | 13 KPIs com numerador, denominador, janela e origem (`N/A` sem dados); 7 páginas novas no Streamlit existente | `test_gov_terraform_kpis_cli.py`, `test_gov_dashboard.py` |
| **Terraform × intenção** (`access/terraform_diff.py`) | Compara o que `rbac.yaml` pretende com o que o Terraform do Databricks **declara** | `test_gov_terraform_kpis_cli.py` |
| **MCP** (`mcp/resources/catalog.py`) | Corrigido: devolve `status` explícito (`NOT_CONFIGURED`/`UNAVAILABLE`/`OK`) em vez de catálogo vazio; módulo voltou a ser importável | `test_gov_catalog.py` |
| **CLI, CI e demo** | `argus-gov` (`demo`, `catalog`, `impact`, `terraform-diff`, `finops`, `kpis`, `audit-verify`); workflow `governance.yml`; cenário integrado com relatório reproduzível | `test_gov_scenario_e2e.py` |

### Cenário integrado (plataforma financeira fictícia, dados 100% sintéticos)

`python -m governance.control_plane demo` executa 13 passos: registra o Data Product `payments_settlement`, associa
Owner/Steward, classifica, aplica contrato/SLA, registra pipeline e lineage, valida uma carga saudável, **provoca uma falha
controlada** (chaves nulas e duplicadas + dado velho), abre incidentes com impacto downstream e ação corretiva, bloqueia um
acesso indevido, aprova um acesso legítimo com expiração, registra custo sintético, vincula um modelo de IA e gera o
[relatório consolidado de auditoria](governance/control_plane/reports/demo_audit_report.md). A execução é determinística
(relógio, IDs e chave fixos), então o relatório versionado é **reproduzível byte a byte** e o CI falha se divergir.

### Achados reais (não plantados)

1. **`mcp/resources/catalog.py` era placeholder e nem importava fora do servidor MCP**: o import de `FastMCP` era
   sombreado pelo pacote local `mcp/`, e sem conexão devolvia `{"schemas": {}}` como se fosse um catálogo vazio válido.
2. **O Terraform concede `SELECT` no catálogo inteiro ao grupo `data-analysts`**, mas `governance/access_control.md` diz que
   analistas consultam só Gold: privilégios além da intenção em `bronze`, `silver`, `ml` e `monitoring`. Também há
   `data-engineers` com escrita em `ml`/`monitoring` e `ml-engineers` sem `CREATE_TABLE`/`MODIFY` em `ml`. É o que o código
   declara; nenhum `terraform apply` foi executado.
3. **Lacunas de governança reais**: 7 dos 16 ativos descobertos não têm Data Owner (são citados como `upstream` sem
   contrato) e só 4 têm Steward. O catálogo reporta isso como pendência em vez de preencher.
4. **`dashboard/app.py` usa `streamlit` e `duckdb` sem declará-los no `pyproject.toml`**: foi adicionado o extra `dashboard`
   (`pip install -e ".[dev,dashboard]"`).

### Resultados medidos

| O quê | Resultado | Como foi medido |
|---|---|---|
| Testes do control plane | **121 passaram**, 0 pulados | `pytest tests/governance` (unitários, integração, segurança, contratos, e2e, dashboard) |
| Dashboard | 7 páginas renderizam sem exceção | Streamlit `AppTest` |
| Suíte completa do repositório | 306 passaram, 9 pulados (8 de Spark/Delta opt-in + 1 pré-existente), 0 falhas | `pytest tests` (inclui o pipeline anterior) |
| Cenário integrado | 13 passos; 38 eventos auditados; cadeia de hash íntegra; 7 decisões negadas e 12 permitidas | `argus-gov demo` |
| Reconciliação de custos | `total = alocado + não alocado` exata (Decimal) | `test_cost_reconciliation_is_exact_and_deterministic` |
| Terraform × intenção | não alinhado (excesso em 3 grupos) | `argus-gov terraform-diff` (exit 2) |

Custos são **sintéticos** (fixture + tabela de preços de premissa) e a autorização é **simulação local determinística**.

### Estado: implementado × executado × planejado

| Capacidade | Implementado | Executado e testado | Planejado |
|---|:-:|:-:|:-:|
| Catálogo local, RBAC, ciclo de acessos, auditoria, incidentes, lineage, FinOps, IA, KPIs, dashboard | ✅ | ✅ offline | |
| `UnityCatalogProvider`, `OpenMetadataProvider` | ✅ | ✅ só com cliente falso | execução contra workspace/servidor reais |
| Enforcement de RBAC no Unity Catalog/Snowflake | — | ❌ (simulação local) | aplicar `rbac.yaml` via IaC e medir |
| Billing real (Databricks `system.billing`) | contrato | ❌ | adaptador real quando houver ambiente autorizado |
| Integração com AegisLLM/ThemisAI/RiskCredit | contrato + importação JSON | ✅ com JSON de teste | quando acrescentar valor comprovável |
| Workflow `governance.yml` | ✅ | ❌ ainda não rodou no GitHub | |

### Como rodar (sem custo, tudo local)

```bash
pip install -e ".[dev,dashboard]"
make governance-test                 # suíte do control plane
make governance-demo                 # cenário + relatório + estado para o dashboard
streamlit run dashboard/app.py       # páginas 7 a 13 (Governance Overview ... AI Governance)
python -m governance.control_plane catalog pending
python -m governance.control_plane terraform-diff
```

---

## 🔭 Visão de Longo Prazo

```mermaid
flowchart TB
    n0["v1.x Dados & IA"]
    n1["v2.0 DDD + inference-service"]
    n2["v2.1 gRPC · outbox · CQRS"]
    n3["v2.1 brokers reais + Java"]
    n4["v2.8 RAG avançado"]
    n5["v2.9 MDM Governance"]
    n6["v2.10 Engenharia de dados"]
    n7["v2.2 (planejado) EKS + Istio"]
    n0 --> n1
    n1 --> n2
    n2 --> n3
    n3 --> n4
    n4 --> n5
    n5 --> n6
    n6 --> n7
```

| Versão | Detalhe |
|---|---|
| v1.x | Plataforma de Dados & IA (Lakehouse, MDM, ML, RAG, agentes, governança) |
| v2.0 | DDD + inference-service (REST) + messaging + system design + ADRs 16–24 |
| v2.1 | gRPC + transactional outbox + read models CQRS + Data Product contracts + CI da camada v2 |
| v2.1 | Kafka/RabbitMQ com broker real + customer-service (Java) compilando e testando |
| v2.8 | RAG avançado: Hybrid Search + reranker + CRAG + prompt registry + eval gate de CI (ADR-026) |
| v2.9 | MDM Governance: steward, review queue, merge/unmerge, remediação, false-merge/split |
| v2.10 | Engenharia de dados: data contracts, CDC, lineage, schema registry, feature store, benchmark |
| v2.2 (planejado) | EKS + Istio + Argo CD · trilha cloud real · Google ADK adapter |

---

## 🗺️ Roadmap

Construído em 20 sprints ao longo de 8 fases + 3 rodadas de auditoria de portfólio, com épicos,
stories e critérios de aceite. Detalhamento completo: **[ROADMAP.md](ROADMAP.md)**.

- **F0 — Fundação & Ingestão** 🟡 Parcial — pipeline local roda via `make seed`/`make test`; o
  `docker-compose up` completo do Sprint 0 e o download interativo do Olist real (Sprint 1) dependem
  de ação manual do usuário (login Kaggle).
- **F1 — Lakehouse (Bronze/Silver) & Data Quality** ✅ Concluída — 92.500 linhas processadas, score DQ
  geral 99,83%.
- **F2 — MDM & Golden Record** ✅ Concluída — Recall 1,0000/Precision 0,9687/F1 0,9841 no matching.
- **F3 — Warehouse / Semantic Layer / BI** ✅ Concluída — paridade de métrica confirmada entre
  dbt/Unity Catalog/Snowflake Semantic Views.
- **F4 — ML / MLOps** ✅ Concluída — ROC-AUC 0,882, 5 segmentos balanceados, SHAP real.
- **F5 — GenAI / RAG / Agentic / MCP** ✅ Concluída — 6 agentes, A2A, MCP, RAG local + Cortex.
- **F6 — Hardening Enterprise (v2)** ✅ Concluída — DDD, gRPC, outbox, CQRS, Data Mesh, broker real,
  serviço Java compilando.
- **F7 — Gaps de auditoria de portfólio (outubro/2026)** ✅ Concluída — Hybrid Search/reranker/CRAG/
  prompt registry/eval gate (Sprint 18), governança de MDM (Sprint 19), data contracts/CDC/lineage/
  schema registry/feature store/benchmark (Sprint 20). 134 passed/1 skipped.

Próximas fases fora desta rodada (ver "Próximos Passos"): `terraform apply` real, trilha cloud real,
Google ADK adapter, Argo CD/EKS ao vivo, incremental dbt/SCD2 no Gold.

---

## 🕓 Histórico e Mudanças

| Versão | Data | O que mudou |
|---|---|---|
| [2.12.0](CHANGELOG.md) | 2026-11-04 | Governance Control Plane: catálogo operacional, RBAC e ciclo de vida de acessos, SLAs e incidentes, lineage com impacto, FinOps sintético, inventário de IA, KPIs, auditoria com hash encadeado, dashboard de governança; correção do recurso MCP de catálogo; relatório Terraform × intenção. 121 testes do módulo; suíte completa 306 passed/9 skipped (ADR-028). |
| [2.11.0](CHANGELOG.md) | 2026-10-21 | Domínio Teradata → Databricks: contrato de dados, manifestos, CDC por `commit_seq`, engines SQLite e Spark/Delta, reconciliação com gate, conversor SQL, assessment, CLI, governança UC, bundle Databricks, CI. 59 testes com Spark/Delta reais (ADR-027). |
| [2.10.0](CHANGELOG.md) | 2026-10-06 | Data contracts, CDC, lineage (OpenLineage-shaped), schema registry, feature store, benchmark real (10.835,6 rec/s). 134 passed/1 skipped. |
| [2.9.0](CHANGELOG.md) | 2026-10-06 | MDM Governance: steward, review queue, merge/unmerge, remediação, false-merge-rate 2,76%. 98 passed/1 skipped. |
| [2.8.0](CHANGELOG.md) | 2026-10-06 | Hybrid Search + reranker + CRAG + prompt registry + eval gate no CI (ADR-026). |
| [2.7.0](CHANGELOG.md) | 2026-09-23 | Human-in-the-loop nativo do LangGraph no orquestrador (ADR-006). |
| [2.6.1](CHANGELOG.md) | 2026-09-11 | Otimização de inferência do modelo fine-tunado (merge + quantização INT8). |
| [2.6.0](CHANGELOG.md) | 2026-09-11 | LoRA / QLoRA fine-tuning sobre Qwen2.5-0.5B-Instruct. |
| [2.4.0](CHANGELOG.md) | 2026-09-10 | Enterprise v2.1: gRPC, outbox, read models CQRS, Data Mesh contracts, CI da camada v2. |
| [2.3.0](CHANGELOG.md) | 2026-09-10 | Enterprise architecture layer (v2): DDD, inference-service, messaging, system design, 24 ADRs. |
| [2.2.0](CHANGELOG.md) | 2026-08-21 | Kubernetes, A2A protocol, AWS Bedrock provider, Arquitetura Hexagonal (ADR-014). |
| [2.1.0](CHANGELOG.md) | 2026-08-21 | Semantic Layer (dbt + Snowflake local + Power BI), RAG completo, API, validação Terraform. |
| [2.0.0](CHANGELOG.md) | 2026-08-14 | Primeira implementação real: Lakehouse, Data Quality, MDM, Grafo, ML — métricas reais de ponta a ponta. |
| [1.1.0](CHANGELOG.md) | 2026-08-10 | Integração dos requisitos do `add2.txt` (RAG local-first, LLM Gateway, memória de agente). |
| [1.0.0](CHANGELOG.md) | 2026-08-10 | Especificação flagship consolidada (ARCHITECTURE.md, ROADMAP.md, DATA_MODEL.md, ADRs). |

Histórico completo e numeração semântica: [CHANGELOG.md](CHANGELOG.md).

---

## 🔮 Próximos Passos

**Próxima etapa (v2.13) — pendências herdadas da v2.11/v2.12:**
- [ ] Conferir a primeira execução dos workflows `governance.yml` e `migration.yml` no GitHub Actions (ainda não rodaram);
- [ ] Executar `UnityCatalogProvider` e `OpenMetadataProvider` contra um workspace/servidor reais (hoje só com clientes falsos);
- [ ] Enforcement real de RBAC: aplicar `rbac.yaml` via IaC no Unity Catalog/Snowflake e medir (hoje a autorização é simulação local);
      incluir a correção do excesso apontado por `terraform-diff` (`SELECT` no catálogo inteiro para `data-analysts`);
- [ ] Adaptador de billing real (Databricks `system.billing`) no lugar do sintético, quando houver ambiente autorizado;
- [ ] Zerar os 23 achados do `ruff check .` que já existiam fora de governança/migração (ex.: `snowflake/local_runner.py`,
      `rag/evaluation/`) para que o `make lint` global passe;
- [ ] Migração Teradata: rodar no Databricks Runtime/Spark 4, validar o bundle (`bundle validate/deploy`) e medir volume representativo;
- [ ] Decidir quanto ao fim das linhas dos demais arquivos (padrão LF) com um `.gitattributes`, para evitar regressões de CRLF no Windows.

**Dependem de ação do usuário (não bloqueiam o restante do trabalho):**
- `terraform apply` contra contas reais de Azure/Databricks/Snowflake — hoje apenas `validate`/`plan`
  são executados, por decisão deliberada de não gerar custo de nuvem sem aprovação explícita;
- Configuração de chaves de LLM reais (Azure OpenAI, OpenAI, Gemini, DeepSeek) para que os agentes
  produzam raciocínio de LLM real;
- Download do dataset Olist real via `make download-olist` (requer login Kaggle interativo; a
  plataforma já degrada corretamente sem ele);
- Conexão de Power BI e Databricks Genie reais — os artefatos (semantic model, DAX, DDL) já estão
  prontos;
- Publicação de uma demo hospedada e um vídeo curto de walkthrough.

**Próximos técnicos (o que eu faria numa v3):**
- "Trilha cloud real" e adapter do Google ADK — deliberadamente fora de escopo do Sprint 18;
- Incremental dbt / SCD2 no Gold — deliberadamente fora de escopo do Sprint 20, para priorizar
  profundidade nos 5 itens reais de engenharia de dados sobre cobertura superficial de 8;
- Wire real de um backend OpenLineage HTTP (hoje `lakehouse/lineage/emitter.py` persiste local);
- Argo CD / GitOps ao vivo contra um cluster EKS real.

---

## ▶️ Como rodar localmente

```bash
git clone https://github.com/Yuri-Fernando/Argus.git
cd Argus
cp .env.example .env
make up        # docker-compose: MinIO, Postgres, MLflow, GX
make seed      # gera os datasets sintéticos e tenta baixar o Olist
make test      # suíte completa — 306 passed, 9 skipped
python -m benchmarks.run_pipeline_benchmark   # benchmark real do pipeline
```

Os componentes de nuvem (Azure, Databricks, Snowflake, Power BI, Cortex) são opcionais, configuráveis
via `terraform/environments/dev`, e não são necessários para explorar o pipeline local. Guia completo:
[docs/deployment.md](docs/deployment.md).

---

## 📁 Estrutura do repositório

```text
agents/            6 agentes (orquestrador, qualidade, recomendação, monitoramento,
                    ingestão de conhecimento, causa-raiz fiscal) + MCP/A2A + LLM Gateway +
                    prompt_registry/ (versionado, rollback não-destrutivo)
api/                FastAPI + GraphQL
apps/              [v2] Angular web-shell + microfrontends (skeleton)
benchmarks/         run_pipeline_benchmark.py + pipeline.md (10.835,6 rec/s, medido) +
                    run_migration_benchmark.py (engine de migração, dados sintéticos)
data/               Geradores sintéticos + documentos (RAG)
data-platform/     [v2] data-products/ — contratos de Data Product (Data Mesh, RFC-001)
data_quality/       Engine de regras + quarentena + contracts/ (schema/SLA por dataset, novo)
dashboard/          Dashboard Streamlit (6 páginas de dados + 7 de governança em governance_pages.py)
databricks/         [v2.11] Asset Bundle + job de migração (escritos, não implantados)
dbt/                Semantic layer (dbt/MetricFlow)
docs/decisions/     ADRs — 26 Architecture Decision Records
governance/         LGPD, segurança de IA, políticas + control_plane/ [v2.12] (catálogo, RBAC, incidentes,
                    lineage/impacto, FinOps, inventário de IA, KPIs, auditoria; python -m governance.control_plane)
ingestion/          Ingestão + cdc/ (snapshot-diff, novo)
k8s/                Manifests Kubernetes
lakehouse/          Pipeline Bronze → Silver + lineage/ (OpenLineage-shaped) + schema_registry/ (novo)
mcp/                Servidor MCP + ferramentas
migration/          [v2.11] teradata/ — contrato, CDC, engines SQLite/Delta, reconciliação, conversão SQL,
                    assessment, governança UC, CLI argus-migrate + docker/ (Spark 3.5.3 + Delta 3.2.1)
mdm/                Entity Resolution + Golden Record + governance/ (steward/review queue/merge, novo)
ml/                 Features, churn, segmentação, reforço, explicabilidade, fine_tuning (LoRA/QLoRA) +
                    feature_store/ (point-in-time, novo)
ml-platform/       [v2] adversarial-evaluation — robustness gate de MLOps (ThemisAI)
notebooks/          9 notebooks executáveis, um por camada
platform/          [v2] messaging (Kafka/RabbitMQ + schemas) + read_models (CQRS) + service-mesh (Istio)
powerbi/            Semantic model, DAX, dashboard
rag/                RAG cloud (Cortex) + local-first: retrieval/ (hybrid_search/reranker/crag, novo),
                    evaluation/ (eval_gate.py, novo)
services/          [v2] Serviços de domínio DDD: inference-service (Python, ✅) +
                    customer-service (Java/Spring, ✅ compila e testa)
snowflake/          DDL, semantic views, local runner (DuckDB)
terraform/          IaC — Azure/Databricks/Snowflake (v1) + AWS modules EKS/MSK (v2, referência)
tests/              Pirâmide de testes (unit/integration/data/ml/ai) + bdd/ (behave) — suíte completa 306 passed/9 skipped;
                    governance/ — 121 passed (control plane + dashboard AppTest);
                    migration/ — 51 offline + 8 Spark/Delta reais (59 passed no container)
docs/system-design/ [v2] 15 docs de system design
docs/c4/           [v2] C4 model (Mermaid)
docs/rfc/          [v2] RFC-001 Data Mesh, RFC-002 ML Platform
docs/standards/    [v2] padrões de código / API / observabilidade
```

Árvore completa e anotada: [ARCHITECTURE.md §20](ARCHITECTURE.md#20-repository-structure).

---

## 📚 Documentação

| Documento | Conteúdo |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Arquitetura completa, diagramas, racional de cada ferramenta |
| [ROADMAP.md](ROADMAP.md) | 20 sprints, épicos, stories, critérios de aceite |
| [CHANGELOG.md](CHANGELOG.md) | Histórico de versões |
| [BUILD_LOG.md](BUILD_LOG.md) | Log vivo de implementação — fonte de verdade entre releases |
| [DATA_MODEL.md](DATA_MODEL.md) | Datasets, schemas, modelo dimensional |
| [docs/decisions/](docs/decisions/) | ADRs — 28 decisões de arquitetura documentadas |
| [docs/decisions/ADR-028-governance-control-plane.md](docs/decisions/ADR-028-governance-control-plane.md) | Governance Control Plane: decisões, consequências e limites |
| [docs/governance/AUDITORIA_REUSO.md](docs/governance/AUDITORIA_REUSO.md) | Auditoria do que já existia (5 categorias) e achados |
| [governance/control_plane/README.md](governance/control_plane/README.md) | Guia do control plane: uso, módulos, o que é real × não executado |
| [governance/control_plane/reports/demo_audit_report.md](governance/control_plane/reports/demo_audit_report.md) | Relatório consolidado de auditoria do cenário integrado (reproduzível) |
| [docs/decisions/ADR-027-teradata-modernization.md](docs/decisions/ADR-027-teradata-modernization.md) | Domínio Teradata → Databricks: decisões, consequências e limites |
| [migration/README.md](migration/README.md) | Guia do domínio de migração: estado, uso, layout |
| [docs/migration/AVALIACAO_POC.md](docs/migration/AVALIACAO_POC.md) | Avaliação do material de partida e 12 defeitos corrigidos |
| [docs/migration/EVIDENCE.md](docs/migration/EVIDENCE.md) | Evidências medidas, o que não foi executado e premissas |
| [docs/decisions/ADR-026-hybrid-search-reranker-crag.md](docs/decisions/ADR-026-hybrid-search-reranker-crag.md) | Hybrid Search/reranker/CRAG — achados honestos de regressão/correção |
| [docs/system-design/](docs/system-design/) | System design: requisitos, capacidade, escala, HA, consistência, cache, segurança, observabilidade, DR, trade-offs |
| [docs/c4/](docs/c4/) | C4 model — context / container / component (Mermaid) |
| [docs/rfc/](docs/rfc/) | RFC-001 Data Mesh · RFC-002 ML Platform |
| [docs/standards/](docs/standards/) | Padrões de código, API design e observabilidade |
| [benchmarks/pipeline.md](benchmarks/pipeline.md) | Benchmark real do pipeline + extrapolação de custo documentada |
| [governance/](governance/) | Governança, LGPD, segurança de IA |
| [services/inference-service/](services/inference-service/) | Serviço DDD de referência (Strategy/Factory/Adapter) |

---

## ⚠️ Limitações

- Nenhum componente de nuvem (Azure, Databricks, Snowflake, Power BI) foi provisionado de verdade —
  `terraform validate`/`plan` passam, `apply` nunca foi executado;
- Os provedores de LLM (Azure OpenAI, OpenAI, Gemini, DeepSeek, Bedrock) estão sem credencial real
  neste ambiente — os adaptadores existem e são testados estruturalmente, mas não geram raciocínio de
  LLM ao vivo;
- O dataset Olist real não foi baixado (requer login Kaggle interativo) — toda métrica listada vem do
  conjunto sintético ou do que já estava disponível;
- `BM25Index` (Hybrid Search) não suporta filtro de metadado — só o lado dense do Hybrid Search
  respeita `where` (documentado em ADR-026, não escondido);
- O lineage emitido (`lakehouse/lineage/emitter.py`) segue o formato do spec OpenLineage, mas não usa
  a lib `openlineage-python` nem envia para um backend HTTP real — é persistência local (SQLite + JSONL);
- O feature store (`ml/feature_store/store.py`) é um SQLite mínimo, correto para point-in-time, mas
  não é uma solução de escala de produção (ex.: Feast, Tecton);
- O benchmark de pipeline (10.835,6 rec/s) mede pandas local em uma máquina, não um cluster Databricks
  distribuído — documentado explicitamente em `benchmarks/pipeline.md`;
- Service Mesh (Istio) e Argo CD/GitOps têm manifests válidos mas nunca foram exercitados contra um
  cluster real (requer EKS provisionado);
- **Migração Teradata (v2.11.0):** nenhum Teradata real, TPT ou workspace Databricks foi usado; o engine
  Delta rodou em Spark 3.5.3 local (não em Databricks Runtime nem Spark 4); o bundle Databricks, o
  inventário DBC, o template TPT, o gerador de governança Unity Catalog e o workflow de CI estão escritos,
  mas nunca foram executados contra os sistemas reais;
- O engine Delta está correto, mas não otimizado para batches pequenos (~220 s para 4 batches de ~35
  eventos no container); o throughput de ~3.800 eventos/s é do engine SQLite com dados sintéticos;
- A estimativa de esforço do assessment (horas por status) é heurística de planejamento, não medição;
- **Governança (v2.12.0):** a autorização é uma simulação local determinística: não há enforcement no Unity Catalog/Snowflake,
  e o relatório Terraform × intenção compara com o que o código **declara** (nada foi aplicado). `UnityCatalogProvider` e
  `OpenMetadataProvider` foram testados só com clientes falsos, nunca contra um workspace/servidor reais. Custos de FinOps são
  sintéticos. A auditoria com hash encadeado detecta adulteração, não a impede (ancore o hash da ponta fora do banco). Nenhuma
  aresta de lineage `inferred` é materializada hoje. O workflow `governance.yml` ainda não rodou no GitHub. Conformidade
  (LGPD/BACEN) aparece como mapeamento de controles, não certificação;
- `ruff check .` na raiz acusa 23 achados pré-existentes em módulos fora de governança/migração (ex.: `snowflake/local_runner.py`,
  `rag/evaluation/`); o código novo passa limpo nos workflows próprios.

---

## Status

🟡 **Em desenvolvimento** — pipeline completo e funcional em ambiente local, 306 testes passando
(`pytest`, 9 pulados), CI verde com eval gate de qualidade de RAG. Deploy em nuvem real (Azure, Databricks,
Snowflake, Power BI) ainda não executado, por decisão deliberada de não gerar custo de nuvem sem
aprovação explícita. Domínio de migração Teradata → Databricks (v2.11.0) validado com Spark/Delta reais
em container local (59 testes); Teradata e Databricks reais não foram usados. Governance Control Plane (v2.12.0)
validado offline (121 testes, cenário integrado reproduzível); nenhum Unity Catalog/Snowflake/OpenMetadata real consultado.

---

## Contexto / Observações

Peça de portfólio pessoal — não afiliado a nenhuma empresa real; "Customer Intelligence" é um domínio
de negócio simulado para demonstrar competência técnica, não um produto comercial. Todo dado é
público/anonimizado (Olist) ou sintético; nenhum dado pessoal real é utilizado neste repositório.
Estimativas de custo de nuvem são extrapolações documentadas a partir de preços públicos, nunca uma
fatura real. Números de desempenho (benchmark de pipeline, latência de inferência) são medições de uma
única máquina local, não de infraestrutura de produção.

---

## 🔗 Projetos Relacionados

Argus é o **flagship de arquitetura** de um portfólio de projetos especializados. Cada um prova um
recorte; o Argus mostra como eles se encaixam.

```text
                         ENTERPRISE AI SYSTEMS
                                   │
          ┌────────────────────────┼────────────────────────┐
          │                        │                        │
    AI / ML / DATA           SOFTWARE ARCH.           CLOUD PLATFORM
          │                        │                        │
   ML · RAG · Agents        DDD · EDA · CQRS         AWS · K8s · IaC
   Adversarial ML           Kafka · RabbitMQ         Service Mesh · GitOps
   Data Eng · MLOps         Java · Python            Observability
          │                        │                        │
          └────────────────────────┼────────────────────────┘
                                   │
                                 ARGUS
```

| Projeto | Papel no portfólio | Ligação com o Argus |
|---|---|---|
| **ThemisAI** | AI Governance + AI Security + **Adversarial ML** (`core/adversarial_ml/`) | Gera o `ModelSecurityReport` que o `ml-platform/adversarial-evaluation/` do Argus usa como *production robustness gate* |
| **Enterprise Automation** | Cloud Platform Engineering (Terraform · EKS · GitOps · policy-as-code) | É a plataforma de infraestrutura+entrega sobre a qual o Argus roda (`docs/platform-consumers.md` de lá) |
| **RetentIQ** | Event-Driven SaaS (Kafka · RabbitMQ · CQRS · Next.js) | Mesma stack event-driven do `platform/messaging/` do Argus, aplicada a um produto SaaS |
| **VisionGuard** | Computer Vision (YOLO + ResNet) + **Adversarial Vision** (FGSM/PGD/patch) | Caso de uso de visão da trilha de AI Security; alimenta o mesmo gate |
| **Self-Evolving RL-PID-AGV** | RL + Controle + **Robust/Adversarial RL** | Caso de uso de RL da trilha de AI Security |
| **Credit Score (AWS)** | ML serverless (Lambda/SageMaker) + **Adversarial tabular** | Caso de uso tabular da trilha de AI Security |
| **Churn Intelligence** | ML + RAG + streaming distribuído + **Robustness Testing** | Caso de uso de robustez tabular empresarial |
| **AI Network Optimizer** | Telecom (O-RAN/xApp) · microsserviços gRPC · K8s + HPA | Referência de microsserviços cloud-native num domínio diferente |

---

## 🤖 Autor

**Yuri Fernando Dubbern**

Engenharia Elétrica · Ciência da Computação · Inteligência Artificial ·
Sistemas Embarcados · Projeto de Hardware · Pesquisa e Desenvolvimento

[LinkedIn](https://www.linkedin.com/in/yuridubbern) · [GitHub](https://github.com/Yuri-Fernando) · [Lattes](http://lattes.cnpq.br/7151392692642166) · [Linktree](https://linktr.ee/yuri.f.dubbern)

---

## Licença

MIT — ver [LICENSE](LICENSE). Todo dado é público/anonimizado (Olist) ou sintético; nenhum dado pessoal real é utilizado neste repositório.
