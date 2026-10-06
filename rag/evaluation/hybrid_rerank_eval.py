"""Hit-rate@k for three retrieval stages — dense-only, hybrid (BM25+dense via RRF), and
hybrid+reranked — scored against the same `golden_questions.py` set `precision_at_k.py` uses.

Extends `rag/evaluation/` per the portfolio audit §2's "RAG/agent evals" gap: the existing
`precision_at_k.py` only measured the dense-only baseline; this measures whether
`rag/retrieval/hybrid_search.py` and `rag/retrieval/reranker.py` actually improve on it, on this
project's own corpus, rather than asserting they do by citing the literature.

Metric convention — same as `precision_at_k.py`, intentionally: a question counts as a "hit" at k
if ANY of its top-k retrieved chunks' `doc_type` is in the question's `expected_doc_types`. This
is a hit-rate, not textbook recall (which would need "fraction of all relevant chunks retrieved",
and the golden set only labels expected *documents*, not an exhaustive relevant-chunk set) — named
`hit_rate_at_k` here (not `recall_at_k`) specifically to avoid the mislabeling a stricter reading
of Constitution Article IV ("No Invention") would flag. `precision_at_k.py` itself is really this
same metric under an imprecise name predating this file; left as-is there to avoid an unrelated
rename.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from rag.embeddings.embedder import LocalEmbedder
from rag.embeddings.ingest import ingest_documents
from rag.evaluation.golden_questions import GOLDEN_QUESTIONS
from rag.local_stack.vector_store import ChromaVectorStore
from rag.retrieval.hybrid_search import BM25Index, HybridSearcher
from rag.retrieval.reranker import CrossEncoderReranker

RERANK_POOL_SIZE = 10  # candidates fetched pre-rerank, same rationale as crag.py's rerank_pool_size


@dataclass
class StageResult:
    stage: str
    hits: int
    num_questions: int
    hit_rate_at_k: float


@dataclass
class QuestionDetail:
    question: str
    expected_doc_types: tuple[str, ...]
    dense_hit: bool
    hybrid_hit: bool
    reranked_hit: bool


def _hit(retrieved_doc_types: list[str], expected_doc_types: tuple[str, ...]) -> bool:
    return any(dt in expected_doc_types for dt in retrieved_doc_types)


def evaluate_hybrid_and_rerank(k: int = 3) -> dict:
    """Run the golden set through dense-only, hybrid, and hybrid+reranked retrieval and compute
    hit_rate@k for each stage, plus per-question detail."""
    embedder = LocalEmbedder()
    reranker = CrossEncoderReranker()
    tmp_dir = tempfile.mkdtemp(prefix="rag_hybrid_rerank_eval_chroma_")

    try:
        store = ChromaVectorStore(persist_directory=tmp_dir, embedding_fn=embedder)
        store, chunk_count, records = ingest_documents(
            embedder=embedder, vector_store=store, return_records=True
        )
        bm25_index = BM25Index(records)
        searcher = HybridSearcher(vector_store=store, bm25_index=bm25_index, embedder=embedder)

        details: list[QuestionDetail] = []
        for gq in GOLDEN_QUESTIONS:
            query_embedding = embedder([gq.question])[0]

            dense_matches = store.query(query_embedding, top_k=k)
            dense_doc_types = [m.record.metadata.get("doc_type", "") for m in dense_matches]
            dense_hit = _hit(dense_doc_types, gq.expected_doc_types)

            hybrid_matches = searcher.search(gq.question, top_k=k, dense_k=RERANK_POOL_SIZE, bm25_k=RERANK_POOL_SIZE)
            hybrid_doc_types = [m.record.metadata.get("doc_type", "") for m in hybrid_matches]
            hybrid_hit = _hit(hybrid_doc_types, gq.expected_doc_types)

            # Rerank over a wider fused pool, then truncate to k — the two-stage pattern
            # reranker.py's docstring describes.
            pool = searcher.search(gq.question, top_k=RERANK_POOL_SIZE, dense_k=RERANK_POOL_SIZE, bm25_k=RERANK_POOL_SIZE)
            pool_records = [m.record for m in pool]
            reranked = reranker.rerank(gq.question, pool_records, top_k=k)
            reranked_doc_types = [m.record.metadata.get("doc_type", "") for m in reranked]
            reranked_hit = _hit(reranked_doc_types, gq.expected_doc_types)

            details.append(
                QuestionDetail(
                    question=gq.question,
                    expected_doc_types=gq.expected_doc_types,
                    dense_hit=dense_hit,
                    hybrid_hit=hybrid_hit,
                    reranked_hit=reranked_hit,
                )
            )
    finally:
        # Same Windows/Chroma sqlite-handle caveat precision_at_k.py documents.
        shutil.rmtree(tmp_dir, ignore_errors=True)

    def _stage(name: str, attr: str) -> StageResult:
        hits = sum(1 for d in details if getattr(d, attr))
        n = len(details)
        return StageResult(stage=name, hits=hits, num_questions=n, hit_rate_at_k=round(hits / n, 4) if n else 0.0)

    stages = [
        _stage("dense_only", "dense_hit"),
        _stage("hybrid_bm25_dense", "hybrid_hit"),
        _stage("hybrid_plus_rerank", "reranked_hit"),
    ]

    return {
        "k": k,
        "chunk_count": chunk_count,
        "num_questions": len(details),
        "stages": [
            {"stage": s.stage, "hits": s.hits, "num_questions": s.num_questions, "hit_rate_at_k": s.hit_rate_at_k}
            for s in stages
        ],
        "details": [
            {
                "question": d.question,
                "expected_doc_types": list(d.expected_doc_types),
                "dense_hit": d.dense_hit,
                "hybrid_hit": d.hybrid_hit,
                "reranked_hit": d.reranked_hit,
            }
            for d in details
        ],
    }


def _print_report(report: dict) -> None:
    print(f"Indexed {report['chunk_count']} chunks, {report['num_questions']} golden questions, k={report['k']}")
    for stage in report["stages"]:
        print(f"  {stage['stage']:>20s}: hit_rate@{report['k']} = {stage['hit_rate_at_k']} ({stage['hits']}/{stage['num_questions']})")
    print()
    for d in report["details"]:
        marks = f"dense={'H' if d['dense_hit'] else 'M'} hybrid={'H' if d['hybrid_hit'] else 'M'} rerank={'H' if d['reranked_hit'] else 'M'}"
        print(f"[{marks}] {d['question']}")


if __name__ == "__main__":
    report = evaluate_hybrid_and_rerank(k=3)
    _print_report(report)

    out_path = Path(__file__).resolve().parent / "hybrid_rerank_eval_results.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nFull report written to {out_path}")
