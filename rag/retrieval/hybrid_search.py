"""Hybrid Search — BM25 (lexical) + dense vector search, fused by Reciprocal Rank Fusion (RRF).

Built per the audit gap "Hybrid Search BM25+dense" (`Auditoria_Portfolio_Skills_Stacks_Repos_
Certificacoes.txt` §2) and `docs/decisions/ADR-026-hybrid-search-reranker-crag.md`. Dense-only
retrieval (`rag/local_stack/vector_store.py`) misses exact-term matches a short, legalistic policy
sentence often depends on (e.g. "R$ 1,000", "30 days", "SHA-256") — semantically-close paraphrases
score similarly to the exact figure under a dense embedding, which is precisely where a sparse
lexical signal (BM25) disambiguates. RRF (Cormack, Clarke & Buettcher, 2009) is the standard,
parameter-light way to combine two independently-ranked lists without needing their raw scores to
be on a comparable scale — cosine-similarity-like dense scores and BM25's unbounded term-frequency
scores are not otherwise comparable.

`BM25Index` is built from the *same* `VectorRecord`s the dense store indexes (see
`build_hybrid_searcher` below, which reuses `rag.embeddings.ingest.ingest_documents` rather than
re-parsing documents a second time) — one corpus, two retrieval signals, never two sources of
truth for "what documents exist" per ARCHITECTURE.md §1.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from rag.local_stack.vector_store import EmbeddingFunction, VectorRecord, VectorStore

if TYPE_CHECKING:
    from rag.embeddings.embedder import LocalEmbedder

# Standard RRF smoothing constant from Cormack et al. 2009 — large enough that a document's exact
# rank position matters less than *whether* it appears near the top of either list at all, which
# is the property that makes RRF robust to one signal (e.g. BM25 on a very short query) being
# noisy.
RRF_K = 60


def _tokenize(text: str) -> list[str]:
    """Minimal whitespace+lowercase tokenizer. No stemming/stopword removal: the policy corpus is
    small (a few dozen chunks) and mixes English headings with Portuguese legal terms (LGPD, CDC
    Art. 49), so a language-specific stemmer would need per-language branching for little benefit
    at this corpus size — kept simple and auditable instead, same trade-off `golden_questions.py`
    documents for not over-engineering the eval harness.
    """
    return [tok for tok in text.lower().split() if tok]


class BM25Index:
    """Thin wrapper around `rank_bm25.BM25Okapi` that keeps the id/record mapping BM25 itself has
    no concept of — the same "FAISS has no metadata store" trade-off `vector_store.py` documents
    for its own alternative backend, here for BM25's.
    """

    def __init__(self, records: Sequence[VectorRecord]) -> None:
        from rank_bm25 import BM25Okapi

        self._records: list[VectorRecord] = list(records)
        self._tokenized_corpus = [_tokenize(r.text) for r in self._records]
        self._bm25 = BM25Okapi(self._tokenized_corpus) if self._tokenized_corpus else None

    def __len__(self) -> int:
        return len(self._records)

    def query(self, query_text: str, *, top_k: int) -> list[tuple[VectorRecord, float]]:
        """Return up to `top_k` `(record, bm25_score)` pairs, best first.

        Known, documented limitation (same posture as `vector_store.py::FaissVectorStore`'s
        own trade-offs, not hidden): unlike `ChromaVectorStore.query`, this has no `where`
        metadata filter — `rank_bm25` has no concept of metadata at all, only raw term scores
        over the whole corpus. `HybridSearcher.search()` passes `where` only to the dense side;
        the BM25 side always searches unfiltered. In practice this gives hybrid search an
        incidental robustness property, confirmed empirically in
        `rag/evaluation/crag_eval.py`'s adversarial-filter eval: a wrong metadata filter degrades
        the dense signal but the BM25 signal bypasses it entirely, which is part of why CRAG's
        correction loop recovers as reliably as its measured results show.
        """
        if self._bm25 is None:
            return []
        scores = self._bm25.get_scores(_tokenize(query_text))
        ranked_indices = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:top_k]
        return [(self._records[i], float(scores[i])) for i in ranked_indices]


def reciprocal_rank_fusion(
    ranked_id_lists: Sequence[Sequence[str]],
    *,
    k: int = RRF_K,
) -> dict[str, float]:
    """Fuse any number of ranked id lists into one score per id: `sum(1 / (k + rank))` across
    every list the id appears in (1-indexed rank; an id absent from a list contributes 0 for that
    list — this is the actual RRF formula, not a weighted average of normalized scores, which is
    the common mistake it's meant to avoid).
    """
    scores: dict[str, float] = {}
    for ranked_ids in ranked_id_lists:
        for rank, doc_id in enumerate(ranked_ids, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    return scores


@dataclass
class HybridMatch:
    """One fused result, keeping both signals' individual rank around — `dense_rank`/`bm25_rank`
    are `None` when the record wasn't retrieved by that signal at all, which is itself useful
    evidence for the CRAG grading step (`rag/retrieval/crag.py`) and for the eval harness.
    """

    record: VectorRecord
    dense_rank: int | None
    bm25_rank: int | None
    rrf_score: float


class HybridSearcher:
    """Combines a dense `VectorStore` and a `BM25Index` over the same corpus via RRF."""

    def __init__(
        self,
        *,
        vector_store: VectorStore,
        bm25_index: BM25Index,
        embedder: EmbeddingFunction,
    ) -> None:
        self.vector_store = vector_store
        self.bm25_index = bm25_index
        self.embedder = embedder

    def search(
        self,
        query_text: str,
        *,
        top_k: int = 5,
        dense_k: int = 20,
        bm25_k: int = 20,
        where: dict | None = None,
    ) -> list[HybridMatch]:
        """Retrieve `top_k` fused results.

        `dense_k`/`bm25_k` over-fetch from each signal before fusion (standard RRF practice: fuse
        on a wider candidate pool than the final `top_k`, so a document ranked e.g. 15th by one
        signal but 1st by the other can still surface).
        """
        query_embedding = self.embedder([query_text])[0]
        dense_matches = self.vector_store.query(query_embedding, top_k=dense_k, where=where)
        bm25_results = self.bm25_index.query(query_text, top_k=bm25_k)

        dense_ids = [m.record.id for m in dense_matches]
        bm25_ids = [record.id for record, _ in bm25_results]

        fused_scores = reciprocal_rank_fusion([dense_ids, bm25_ids])

        id_to_record: dict[str, VectorRecord] = {m.record.id: m.record for m in dense_matches}
        for record, _ in bm25_results:
            id_to_record.setdefault(record.id, record)

        dense_rank = {doc_id: i + 1 for i, doc_id in enumerate(dense_ids)}
        bm25_rank = {doc_id: i + 1 for i, doc_id in enumerate(bm25_ids)}

        ranked_ids = sorted(fused_scores, key=lambda doc_id: fused_scores[doc_id], reverse=True)
        top_ids = ranked_ids[:top_k]

        return [
            HybridMatch(
                record=id_to_record[doc_id],
                dense_rank=dense_rank.get(doc_id),
                bm25_rank=bm25_rank.get(doc_id),
                rrf_score=fused_scores[doc_id],
            )
            for doc_id in top_ids
        ]


def build_hybrid_searcher(
    documents_dir: str | Path | None = None,
    *,
    persist_directory: str | None = None,
    embedder: "LocalEmbedder | None" = None,
    vector_store: VectorStore | None = None,
) -> HybridSearcher:
    """Ingest the policy documents (reusing `rag.embeddings.ingest.ingest_documents` — no
    re-implementation of parsing/embedding here) and build a `HybridSearcher` over the resulting
    records.

    Kept as a free function rather than a `HybridSearcher` constructor because ingestion is an
    I/O-bound, possibly-expensive step (parses + embeds every document) that callers may want to
    do once and reuse, or skip entirely by passing a pre-populated `vector_store` plus `records`
    obtained elsewhere.
    """
    from rag.embeddings.embedder import LocalEmbedder
    from rag.embeddings.ingest import DEFAULT_PERSIST_DIR, ingest_documents
    from rag.parsing.load_documents import DEFAULT_DOCUMENTS_DIR

    documents_dir = documents_dir or DEFAULT_DOCUMENTS_DIR
    persist_directory = persist_directory or DEFAULT_PERSIST_DIR
    embedder = embedder or LocalEmbedder()

    store, _count, records = ingest_documents(
        documents_dir,
        persist_directory=persist_directory,
        embedder=embedder,
        vector_store=vector_store,
        return_records=True,
    )
    bm25_index = BM25Index(records)
    return HybridSearcher(vector_store=store, bm25_index=bm25_index, embedder=embedder)
