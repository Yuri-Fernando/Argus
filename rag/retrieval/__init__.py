"""Retrieval-stage extensions on top of `rag/local_stack/vector_store.py`'s dense-only search:
Hybrid Search (BM25 + dense, `hybrid_search.py`), a cross-encoder reranker (`reranker.py`), and
Corrective RAG (`crag.py`). Closes the "Hybrid Search BM25+dense; reranker; CRAG" gap from
`Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt` §2 — see
`docs/decisions/ADR-026-hybrid-search-reranker-crag.md`.
"""
