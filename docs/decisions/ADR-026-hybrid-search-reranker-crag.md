# ADR-026 — Hybrid Search (BM25+dense) + Cross-Encoder Reranker + Corrective RAG (CRAG)

**Status:** Aceito
**Data:** 2026-10-06

## Contexto

`Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt` §2 ("AGENTIC AI / RAG / LLMOPS") lista seis gaps do Argus: "executar uma trilha cloud real; Google ADK adapter; Hybrid Search BM25+dense; reranker; CRAG; RAG/agent evals; prompt registry; eval gate no CI." Dos oito itens, dois (trilha cloud real e ADK adapter) estão explicitamente fora do escopo desta ADR — custam dinheiro/dependem de decisão do usuário e são um pacote de trabalho separado. Os seis restantes são implementáveis localmente agora, sobre o stack de RAG local-first já existente ([ADR-011](ADR-011-local-rag-stack.md)): `rag/local_stack/vector_store.py` (dense-only), `rag/embeddings/`, `rag/evaluation/` (`precision_at_k.py`, `golden_questions.py`).

O retrieval dense-only tem um ponto ciego conhecido: paráfrases semanticamente próximas de um número/termo exato (ex. "R$ 1.000", "30 dias", "SHA-256") podem pontuar de forma parecida sob um embedding, exatamente onde um sinal léxico (BM25) desambiguaria. Separadamente, nenhum mecanismo hoje corrige uma recuperação ruim antes de responder — o primeiro resultado de `vector_store.py::query` é usado como está.

## Decisão

### Hybrid Search (BM25 + dense via RRF)

`rag/retrieval/hybrid_search.py` — `BM25Index` (wrapper fino sobre `rank_bm25.BM25Okapi`, mesmo "sem filtro de metadado nativo" trade-off que `vector_store.py::FaissVectorStore` já documenta) + `HybridSearcher`, fundindo as duas listas rankeadas via **Reciprocal Rank Fusion** (Cormack, Clarke & Buettcher, 2009) — escolhido sobre uma média ponderada de scores normalizados porque dense (similaridade de cosseno) e BM25 (term-frequency não-limitado) não são comparáveis na mesma escala; RRF não precisa que sejam.

### Reranker (cross-encoder)

`rag/retrieval/reranker.py::CrossEncoderReranker`, modelo `cross-encoder/ms-marco-MiniLM-L-6-v2` (open-source, ~67M parâmetros, roda em CPU) — reordena o pool candidato do Hybrid Search por relevância joint-encoded, padrão de duas etapas padrão da indústria (retrieval rápido e amplo → rerank caro e preciso só no topo).

### CRAG (Corrective RAG)

`rag/retrieval/crag.py` — grafo LangGraph (mesma framework e estilo de nó/aresta condicional de `agents/orchestrator/customer_intelligence_agent.py`, por consistência arquitetural) que avalia a relevância dos documentos rerankeados e decide entre: usar como está (`CORRECT`), reescrever a query e tentar de novo (`AMBIGUOUS`), ou ampliar a busca descartando filtros (`INCORRECT`) — até um limite de tentativas. Implementado como **factory** (`build_crag_graph`), não um singleton de módulo como o orquestrador, porque este grafo depende de um `HybridSearcher`/`CrossEncoderReranker` injetados (recursos caros que não devem ser construídos em import-time).

### RAG/agent evals estendidos

`rag/evaluation/hybrid_rerank_eval.py` (hit_rate@k para dense-only vs. hybrid vs. hybrid+rerank) e `rag/evaluation/crag_eval.py` (correction_rate do CRAG sob um filtro de metadado deliberadamente errado) — ambos salvam JSON (`*_results.json`), mesmo padrão de `precision_at_k.py`.

### Prompt registry

`agents/prompt_registry/` — `PromptRegistry`, versionado, com histórico não-destrutivo e rollback por ponteiro. `mcp/prompts/enterprise_analytics.py` passa a ler seus dois templates do registry em vez de tê-los como constantes de módulo hardcoded.

### Eval gate no CI

`rag/evaluation/eval_gate.py` + job novo `rag-eval-gate` em `.github/workflows/ci.yml` — roda os três evals e falha o CI se qualquer métrica cair abaixo do threshold medido (ver CHANGELOG [2.8.0] para os números reais da primeira medição).

## Achados honestos (medidos, não assumidos)

- **Hybrid (BM25+dense) sozinho pode regredir vs. dense-only num corpus pequeno**: medido 0,9333 vs. 1,0 do dense-only neste corpus de 24 chunks — o reranking seguinte recupera para 1,0. Não escondido: documentado em `hybrid_rerank_eval.py` e no CHANGELOG.
- **`BM25Index` não respeita o filtro `where`** — só o lado dense é filtrado por metadado; o BM25 busca sempre o corpus inteiro. Isso deu ao Hybrid Search uma robustez incidental contra filtro de metadado errado, confirmada no `crag_eval.py` (correction_rate=1,0 nas 12 perguntas com filtro genuinamente errado) — mas é importante entender que parte dessa robustez vem dessa limitação, não só do loop de correção do CRAG.

## Alternativas consideradas

1. **Rerank sem fusão RRF prévia (só BM25 ou só dense, rerankeado)** — rejeitado: perderia exatamente o sinal que a fusão existe para capturar (o outro extrator "enxergar" o que um só não veria).
2. **CRAG com grading via LLM-as-judge em vez de heurística sobre o score do cross-encoder** — não descartado, documentado como TODO explícito em `crag.py`/`grade_documents`; heurística escolhida agora pelo mesmo motivo que `customer_intelligence_agent.py::detect_intent` usa heurística de keyword hoje (determinístico, offline, testável sem rede) — mesma postura "heurística agora, LLM depois" já em uso no projeto.
3. **CRAG como singleton de módulo igual ao orquestrador** — rejeitado: este grafo depende de recursos injetados caros (modelos), construí-los em import-time quebraria qualquer importação do módulo que não precisasse rodar CRAG de fato.

## Consequências

- Positivas: o projeto agora demonstra as três técnicas de retrieval mais citadas em vagas de RAG/LLMOps (Hybrid Search, reranking, CRAG) com resultados reais medidos no próprio corpus, não só a implementação; o eval gate transforma "a qualidade do retrieval piorou" de um problema descoberto em produção para um PR bloqueado.
- Negativas: mais duas dependências (`rank-bm25`, `sentence-transformers` — esta última já era uma dependência de fato não declarada de `rag/embeddings/embedder.py`, corrigido nesta mesma mudança) e um segundo download de modelo (~67M params) no CI, tornando o job `rag-eval-gate` mais lento que o resto da suíte — por isso está em um job separado, não dentro de `make test`.
