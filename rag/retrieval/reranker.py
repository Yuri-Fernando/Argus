"""Cross-encoder reranker — reorders the top-K `HybridSearcher` results by a real cross-encoder
model, closing the "reranker" gap from the portfolio audit §2
(`docs/decisions/ADR-026-hybrid-search-reranker-crag.md`).

Why a second model after RRF already fused dense+BM25: both dense and BM25 score a
query/document pair *independently* of each other's content — a bi-encoder's dense embedding is
computed once per text, with no query-document interaction. A cross-encoder scores the pair
jointly (the query and the document are concatenated and run through one forward pass), which is
strictly more accurate at judging relevance but far too slow to run over an entire corpus — hence
the standard two-stage pattern: fast first-stage retrieval (hybrid search, here) narrows the
corpus to a manageable candidate pool, then the expensive cross-encoder reranks only that pool.

Model: `cross-encoder/ms-marco-MiniLM-L-6-v2` — a small (~67M params), open-source, CPU-friendly
cross-encoder trained on MS MARCO passage ranking, the standard public baseline for this exact
task. Not multilingual (unlike `rag/embeddings/embedder.py`'s dense model) — the policy corpus's
legal terms (LGPD, "arrependimento") are a minority of the text; the reranker eval
(`rag/evaluation/hybrid_rerank_eval.py`) measures whether this trade-off actually costs anything
on this corpus rather than asserting it does not.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence

from rag.local_stack.vector_store import VectorRecord

DEFAULT_RERANKER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"


class PairScorer(Protocol):
    """Anything that scores (query, document) pairs — injected so tests can exercise the
    reranking/ordering logic deterministically without downloading a model or touching the
    network, same "don't hard-code one vendor/model" instinct as
    `vector_store.py::EmbeddingFunction`.
    """

    def __call__(self, pairs: list[tuple[str, str]]) -> list[float]: ...


@dataclass
class RerankedMatch:
    """One record after reranking, keeping its pre-rerank position so callers (and the eval
    harness) can measure how much reranking actually moved it."""

    record: VectorRecord
    rerank_score: float
    original_rank: int


class CrossEncoderReranker:
    """Reorders a candidate list of `VectorRecord`s by cross-encoder relevance to a query.

    The model is loaded lazily, on first real (non-injected) use — matching
    `rag/embeddings/embedder.py::LocalEmbedder`'s own lazy-load pattern — so importing this module
    never triggers a model download; only calling `.rerank()` without a `scorer` does.
    """

    def __init__(self, *, model_name: str = DEFAULT_RERANKER_MODEL, scorer: PairScorer | None = None) -> None:
        self.model_name = model_name
        self._scorer = scorer
        self._model = None

    def _ensure_model(self) -> None:
        if self._scorer is not None or self._model is not None:
            return
        from sentence_transformers import CrossEncoder

        self._model = CrossEncoder(self.model_name)

    def _score(self, pairs: list[tuple[str, str]]) -> list[float]:
        if self._scorer is not None:
            return list(self._scorer(pairs))
        self._ensure_model()
        return [float(score) for score in self._model.predict(pairs)]

    def rerank(
        self,
        query: str,
        records: Sequence[VectorRecord],
        *,
        top_k: int | None = None,
    ) -> list[RerankedMatch]:
        """Score every `(query, record.text)` pair and return records sorted by score, descending.

        Args:
            query: the user's question.
            records: the candidate pool to reorder (typically `HybridSearcher.search()`'s output,
                mapped back to records) — small by construction (dense_k/bm25_k's fused top_k),
                never the full corpus.
            top_k: if given, truncate to the best `top_k` after reranking.
        """
        if not records:
            return []

        pairs = [(query, record.text) for record in records]
        scores = self._score(pairs)
        if len(scores) != len(records):
            raise ValueError(
                f"Scorer returned {len(scores)} scores for {len(records)} pairs — "
                "a custom `scorer` must return exactly one score per (query, document) pair."
            )

        order = sorted(range(len(records)), key=lambda i: scores[i], reverse=True)
        if top_k is not None:
            order = order[:top_k]

        return [
            RerankedMatch(record=records[i], rerank_score=scores[i], original_rank=i)
            for i in order
        ]
