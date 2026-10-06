"""CRAG (Corrective RAG) correction-rate eval — measures whether `rag/retrieval/crag.py`'s
retry loop actually recovers from a bad initial retrieval, rather than asserting it does.

Adversarial setup: every golden question is deliberately handed the *wrong* metadata filter
(`where={"doc_type": "privacy_policy"}`), simulating a realistic failure mode — an upstream
intent/doc-type router (e.g. `agents/orchestrator/customer_intelligence_agent.py::select_tools`)
guessed wrong and over-constrained the search. For any question whose real expected doc_type is
NOT privacy_policy, this filter makes the first retrieval attempt wrong by construction. CRAG's
`broaden_search` node (triggered on an `INCORRECT` grade) drops the `where` filter entirely on
retry — this eval measures how often that recovers the right answer by the final attempt.

`correction_rate` = (questions that end up correct after >1 attempt) / (questions that were wrong
on attempt 1), restricted to the sub-population for which the injected filter is actually wrong
(privacy_policy questions are excluded — the injected filter happens to be *correct* for them, so
they're not a fair test of the correction mechanism and are reported separately).
"""

from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from rag.embeddings.embedder import LocalEmbedder
from rag.embeddings.ingest import ingest_documents
from rag.evaluation.golden_questions import GOLDEN_QUESTIONS
from rag.local_stack.vector_store import ChromaVectorStore
from rag.retrieval.crag import Grade, run_crag
from rag.retrieval.hybrid_search import BM25Index, HybridSearcher
from rag.retrieval.reranker import CrossEncoderReranker

INJECTED_WRONG_FILTER = {"doc_type": "privacy_policy"}


@dataclass
class CragQuestionResult:
    question: str
    expected_doc_types: tuple[str, ...]
    filter_was_wrong: bool
    attempts: int
    grade: str
    corrected: bool
    final_hit: bool


def _final_context_hits(final_context, expected_doc_types: tuple[str, ...]) -> bool:
    return any(record.metadata.get("doc_type", "") in expected_doc_types for record in final_context)


def evaluate_crag_correction(k: int = 3) -> dict:
    embedder = LocalEmbedder()
    reranker = CrossEncoderReranker()
    tmp_dir = tempfile.mkdtemp(prefix="rag_crag_eval_chroma_")

    try:
        store = ChromaVectorStore(persist_directory=tmp_dir, embedding_fn=embedder)
        store, chunk_count, records = ingest_documents(
            embedder=embedder, vector_store=store, return_records=True
        )
        bm25_index = BM25Index(records)
        searcher = HybridSearcher(vector_store=store, bm25_index=bm25_index, embedder=embedder)

        results: list[CragQuestionResult] = []
        for gq in GOLDEN_QUESTIONS:
            filter_was_wrong = "privacy_policy" not in gq.expected_doc_types
            crag_result = run_crag(
                gq.question,
                searcher,
                reranker,
                top_k=k,
                search_top_k=10,
                where=dict(INJECTED_WRONG_FILTER),
                max_attempts=2,
            )
            final_hit = _final_context_hits(crag_result.final_context, gq.expected_doc_types)
            results.append(
                CragQuestionResult(
                    question=gq.question,
                    expected_doc_types=gq.expected_doc_types,
                    filter_was_wrong=filter_was_wrong,
                    attempts=crag_result.attempts,
                    grade=crag_result.grade.value,
                    corrected=crag_result.corrected,
                    final_hit=final_hit,
                )
            )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    wrong_filter_results = [r for r in results if r.filter_was_wrong]
    recovered = sum(1 for r in wrong_filter_results if r.final_hit)
    multi_attempt = sum(1 for r in wrong_filter_results if r.attempts > 1)
    correction_rate = round(recovered / len(wrong_filter_results), 4) if wrong_filter_results else 0.0

    control_results = [r for r in results if not r.filter_was_wrong]  # privacy_policy questions
    control_hit_rate = (
        round(sum(1 for r in control_results if r.final_hit) / len(control_results), 4)
        if control_results
        else 0.0
    )

    return {
        "k": k,
        "chunk_count": chunk_count,
        "num_questions": len(results),
        "num_questions_with_wrong_injected_filter": len(wrong_filter_results),
        "num_recovered_by_final_attempt": recovered,
        "num_that_retried_more_than_once": multi_attempt,
        "correction_rate": correction_rate,
        "control_group_hit_rate": control_hit_rate,  # sanity check: filter happened to be correct
        "results": [
            {
                "question": r.question,
                "expected_doc_types": list(r.expected_doc_types),
                "filter_was_wrong": r.filter_was_wrong,
                "attempts": r.attempts,
                "grade": r.grade,
                "corrected": r.corrected,
                "final_hit": r.final_hit,
            }
            for r in results
        ],
    }


def _print_report(report: dict) -> None:
    print(f"Indexed {report['chunk_count']} chunks, {report['num_questions']} golden questions, k={report['k']}")
    print(
        f"Injected wrong filter {INJECTED_WRONG_FILTER} on every question. "
        f"{report['num_questions_with_wrong_injected_filter']} questions had a *genuinely* wrong filter."
    )
    print(
        f"correction_rate = {report['correction_rate']} "
        f"({report['num_recovered_by_final_attempt']}/{report['num_questions_with_wrong_injected_filter']} recovered by final attempt)"
    )
    print(f"control_group_hit_rate (filter happened to be correct) = {report['control_group_hit_rate']}")
    print()
    for r in report["results"]:
        tag = "WRONG-FILTER" if r["filter_was_wrong"] else "control"
        mark = "HIT " if r["final_hit"] else "MISS"
        print(f"[{tag:>12s}][{mark}] attempts={r['attempts']} grade={r['grade']:<10s} {r['question']}")


if __name__ == "__main__":
    report = evaluate_crag_correction(k=3)
    _print_report(report)

    out_path = Path(__file__).resolve().parent / "crag_eval_results.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nFull report written to {out_path}")
