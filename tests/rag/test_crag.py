"""Real (no network, no model, no LangGraph mocking) tests for `rag/retrieval/crag.py`. The
LangGraph `StateGraph` itself is real and actually compiled/invoked; only the two expensive
dependencies (hybrid search, cross-encoder) are fakes with programmable, deterministic scores —
exactly the "mock network/LLM calls, never the core logic" split the task asks for: grading,
routing (correct/ambiguous/incorrect), query rewriting, and the attempt-bound retry loop are all
exercised against the real graph.
"""

from __future__ import annotations

from rag.local_stack.vector_store import VectorRecord
from rag.retrieval.crag import Grade, build_crag_graph, run_crag
from rag.retrieval.reranker import CrossEncoderReranker

RECORD_A = VectorRecord(id="a", text="Refunds are processed within 10 business days.", embedding=[])
RECORD_B = VectorRecord(id="b", text="Gold tier requires 8 or more orders in 12 months.", embedding=[])


class FakeHybridSearcher:
    """Returns a scripted sequence of result sets, one per call to `.search()` — lets a test
    script exactly what each CRAG retrieval attempt "finds" and assert on how the graph reacted.
    Also records every call's arguments so broaden_search's effect (widened search_top_k, cleared
    `where`) is independently verifiable, not just inferred from the final answer.
    """

    def __init__(self, result_sequence: list[list[VectorRecord]]) -> None:
        self._result_sequence = result_sequence
        self.calls: list[dict] = []

    def search(self, query_text, *, top_k, dense_k, bm25_k, where=None):
        from rag.retrieval.hybrid_search import HybridMatch

        self.calls.append(
            {"query_text": query_text, "top_k": top_k, "dense_k": dense_k, "bm25_k": bm25_k, "where": where}
        )
        idx = min(len(self.calls) - 1, len(self._result_sequence) - 1)
        records = self._result_sequence[idx]
        return [HybridMatch(record=r, dense_rank=i + 1, bm25_rank=i + 1, rrf_score=1.0) for i, r in enumerate(records)]


def _scorer_from(scores_by_id: dict[str, float]):
    def scorer(pairs):
        return [scores_by_id[doc_text_to_id(doc)] for _, doc in pairs]

    return scorer


def doc_text_to_id(text: str) -> str:
    return {RECORD_A.text: "a", RECORD_B.text: "b"}[text]


def test_correct_grade_finalizes_in_a_single_attempt():
    searcher = FakeHybridSearcher([[RECORD_A, RECORD_B]])
    reranker = CrossEncoderReranker(scorer=_scorer_from({"a": 5.0, "b": 4.0}))  # both above threshold

    result = run_crag("refund timeline", searcher, reranker, relevance_threshold=0.0)

    assert result.grade == Grade.CORRECT
    assert result.attempts == 1
    assert result.corrected is False
    assert {r.id for r in result.final_context} == {"a", "b"}
    assert len(searcher.calls) == 1


def test_ambiguous_grade_triggers_query_rewrite_and_second_attempt_succeeds():
    # Attempt 1: "a" relevant, "b" not -> AMBIGUOUS. Attempt 2: both relevant -> CORRECT.
    searcher = FakeHybridSearcher([[RECORD_A, RECORD_B], [RECORD_A, RECORD_B]])
    scores_per_attempt = iter([{"a": 5.0, "b": -3.0}, {"a": 5.0, "b": 4.0}])

    def scorer(pairs):
        scores = next(scores_per_attempt)
        return [scores[doc_text_to_id(doc)] for _, doc in pairs]

    reranker = CrossEncoderReranker(scorer=scorer)

    result = run_crag("refund timeline", searcher, reranker, relevance_threshold=0.0, max_attempts=2)

    assert result.attempts == 2
    assert result.grade == Grade.CORRECT
    assert result.corrected is True
    assert len(searcher.calls) == 2
    # The second attempt's query must differ from the first — proof rewrite_query actually ran
    # and fed back into retrieval, not just a no-op pass-through.
    assert searcher.calls[1]["query_text"] != searcher.calls[0]["query_text"]
    assert any("rewrote query" in note for note in result.notes)


def test_incorrect_grade_triggers_broaden_search_with_wider_pool_and_no_filter():
    searcher = FakeHybridSearcher([[RECORD_A, RECORD_B], [RECORD_A, RECORD_B]])
    reranker = CrossEncoderReranker(scorer=lambda pairs: [-9.0 for _ in pairs])  # always irrelevant

    result = run_crag(
        "totally unrelated question",
        searcher,
        reranker,
        relevance_threshold=0.0,
        max_attempts=2,
        search_top_k=5,
        where={"doc_type": "refund_policy"},
    )

    assert result.attempts == 2
    assert result.grade == Grade.INCORRECT
    # broaden_search must have widened search_top_k and dropped the metadata filter before retry.
    assert searcher.calls[0]["where"] == {"doc_type": "refund_policy"}
    assert searcher.calls[1]["where"] is None
    assert searcher.calls[1]["dense_k"] > searcher.calls[0]["dense_k"]
    assert any("broadening search" in note for note in result.notes)


def test_max_attempts_reached_falls_back_to_best_effort_context_not_empty():
    searcher = FakeHybridSearcher([[RECORD_A, RECORD_B]] * 5)
    reranker = CrossEncoderReranker(scorer=lambda pairs: [-9.0 for _ in pairs])  # never relevant

    result = run_crag("unanswerable question", searcher, reranker, relevance_threshold=0.0, max_attempts=2)

    assert result.attempts == 2  # bounded, did not loop forever
    assert result.grade == Grade.INCORRECT
    assert result.corrected is False
    # Never-relevant but max attempts hit: still returns *something* (best-effort), not an empty
    # context — matches finalize()'s documented honesty-over-silence posture.
    assert len(result.final_context) > 0
    assert any("best-effort" in note for note in result.notes)


def test_build_crag_graph_compiles_without_a_checkpointer_and_runs_single_shot():
    searcher = FakeHybridSearcher([[RECORD_A]])
    reranker = CrossEncoderReranker(scorer=lambda pairs: [5.0 for _ in pairs])
    graph = build_crag_graph(searcher, reranker, relevance_threshold=0.0)

    final_state = graph.invoke({"question": "q", "top_k": 1, "search_top_k": 5, "notes": []})

    assert "__interrupt__" not in final_state
    assert final_state["grade"] == Grade.CORRECT
