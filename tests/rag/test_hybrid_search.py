"""Real (no network, no model download) tests for `rag/retrieval/hybrid_search.py`'s fusion
logic: BM25Okapi is a real, fast, pure-Python library (no download), and the dense side is a
hand-rolled fake `VectorStore` with fixed scores — so `reciprocal_rank_fusion` and
`HybridSearcher.search()`'s merge/ranking logic are exercised for real, not mocked.
"""

from __future__ import annotations

from rag.local_stack.vector_store import QueryMatch, VectorRecord, VectorStore
from rag.retrieval.hybrid_search import BM25Index, HybridSearcher, reciprocal_rank_fusion

RECORDS = [
    VectorRecord(id="refund_1", text="Customers have 30 days after delivery to request a refund.", embedding=[]),
    VectorRecord(id="delivery_1", text="Orders are considered late after the estimated delivery date passes.", embedding=[]),
    VectorRecord(id="loyalty_1", text="Gold tier requires 8+ orders in a rolling 12 month window.", embedding=[]),
    VectorRecord(id="privacy_1", text="Government ID numbers are stored hashed with SHA-256, never in plaintext.", embedding=[]),
]


class FakeVectorStore(VectorStore):
    """Returns a fixed, caller-supplied ranking regardless of the query embedding — lets tests
    pin down exactly what the dense signal "says" without a real embedding model."""

    def __init__(self, ranked_ids: list[str]) -> None:
        self.ranked_ids = ranked_ids
        self._by_id = {r.id: r for r in RECORDS}

    def upsert(self, records):
        pass

    def query(self, query_embedding, *, top_k=5, where=None):
        ids = self.ranked_ids[:top_k]
        return [
            QueryMatch(record=self._by_id[doc_id], score=1.0 - i * 0.1)
            for i, doc_id in enumerate(ids)
        ]

    def delete(self, ids):
        pass


def _embedder(texts: list[str]) -> list[list[float]]:
    return [[0.0] for _ in texts]


def test_reciprocal_rank_fusion_rewards_documents_ranked_well_in_both_lists():
    scores = reciprocal_rank_fusion([["a", "b", "c"], ["b", "a", "d"]])

    # "a" (rank 1, rank 2) and "b" (rank 2, rank 1) both appear near the top of both lists and
    # should outscore "c"/"d", which only appear in one list each.
    assert scores["a"] > scores["c"]
    assert scores["b"] > scores["d"]
    assert scores["c"] > 0
    assert scores["d"] > 0
    assert "e" not in scores


def test_reciprocal_rank_fusion_is_order_independent_of_list_order_argument():
    a = reciprocal_rank_fusion([["x", "y"], ["y", "x"]])
    b = reciprocal_rank_fusion([["y", "x"], ["x", "y"]])
    assert a == b


def test_bm25_index_finds_exact_term_match_dense_search_might_miss():
    index = BM25Index(RECORDS)
    results = index.query("SHA-256 hashed government ID", top_k=4)

    assert results, "BM25 should return at least one match for an exact-term query"
    top_record, top_score = results[0]
    assert top_record.id == "privacy_1"
    assert top_score > 0


def test_bm25_index_empty_corpus_returns_no_matches():
    index = BM25Index([])
    assert index.query("anything", top_k=5) == []


def test_hybrid_searcher_fuses_dense_and_bm25_signals():
    # Dense signal (deliberately "wrong"/irrelevant ranking) says loyalty_1 is most relevant.
    dense_store = FakeVectorStore(ranked_ids=["loyalty_1", "delivery_1", "refund_1", "privacy_1"])
    bm25_index = BM25Index(RECORDS)
    searcher = HybridSearcher(vector_store=dense_store, bm25_index=bm25_index, embedder=_embedder)

    # BM25 strongly favors refund_1 for this lexical query ("30 days", "refund" both appear).
    # bm25_k=1 keeps only BM25's single best match in the fused ranking, so the other records'
    # near-zero BM25 scores (this is a 4-document toy corpus; everything shares some vocabulary)
    # don't dilute the signal this test is isolating.
    results = searcher.search("How many days to request a refund?", top_k=4, dense_k=4, bm25_k=1)

    ids = [r.record.id for r in results]
    assert "refund_1" in ids
    # refund_1 should rank at least as well as the dense-favored-but-lexically-irrelevant
    # loyalty_1, proving BM25's signal actually influenced the fused ranking rather than being
    # swamped by the dense ranking.
    assert ids.index("refund_1") <= ids.index("loyalty_1")

    top_match = results[0]
    assert top_match.bm25_rank is not None  # retrieved by BM25
    assert top_match.rrf_score > 0


def test_hybrid_searcher_keeps_record_found_by_only_one_signal():
    # Dense signal returns nothing at all for this id; BM25 is the only signal that finds it.
    dense_store = FakeVectorStore(ranked_ids=[])
    bm25_index = BM25Index(RECORDS)
    searcher = HybridSearcher(vector_store=dense_store, bm25_index=bm25_index, embedder=_embedder)

    results = searcher.search("SHA-256 government ID", top_k=4, dense_k=4, bm25_k=4)

    ids = [r.record.id for r in results]
    assert "privacy_1" in ids
    match = next(r for r in results if r.record.id == "privacy_1")
    assert match.dense_rank is None
    assert match.bm25_rank is not None
