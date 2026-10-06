"""Corrective RAG (CRAG) — a LangGraph graph that grades the relevance of retrieved documents
and corrects the retrieval before answering, instead of handing an LLM whatever the first
retrieval pass returned. Closes the "CRAG" gap from the portfolio audit §2 — see
`docs/decisions/ADR-026-hybrid-search-reranker-crag.md`.

Built as a `StateGraph`, the same framework and node/conditional-edge style
`agents/orchestrator/customer_intelligence_agent.py` already uses (consistency over novelty, per
that module's own ADR-011 rationale) — but as a graph **factory** (`build_crag_graph`) rather than
a module-level compiled singleton: this graph's nodes close over a `HybridSearcher` and a
`CrossEncoderReranker`, both of which hold real, possibly-expensive resources (an embedding model,
a cross-encoder model, an open Chroma client) that should not be constructed at import time —
`customer_intelligence_agent.py`'s graph has no such dependency, which is exactly why it can afford
to be a module-level singleton and this graph cannot.

Pipeline per CRAG attempt: retrieve -> rerank -> grade_documents -> {finalize | rewrite_query ->
retry | broaden_search -> retry}. Grading is a real, auditable heuristic over the cross-encoder's
own relevance scores (no LLM-as-judge call) — same "heuristic now, LLM-swap documented as a TODO"
posture `customer_intelligence_agent.py::detect_intent` already takes for intent classification,
so swapping in `agents.llm_gateway.router.complete()`-based grading later changes exactly one
function's internals, not this graph's structure.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, TypedDict

from langgraph.graph import END, StateGraph

from rag.local_stack.vector_store import VectorRecord
from rag.retrieval.hybrid_search import HybridSearcher
from rag.retrieval.reranker import CrossEncoderReranker, RerankedMatch

# Cross-encoder logit threshold above which a (query, document) pair counts as "relevant".
# ms-marco-MiniLM-L-6-v2 outputs an unbounded real-valued relevance logit, not a probability — 0.0
# is the model's own natural decision boundary (its training objective is a pairwise/pointwise
# ranking loss centered there), and empirically (`rag/evaluation/hybrid_rerank_eval.py`'s results)
# separates this corpus's genuinely on-topic chunks from off-topic ones. Exposed as a parameter,
# not hard-coded, so the eval harness can sweep it.
DEFAULT_RELEVANCE_THRESHOLD = 0.0

# Bounded like customer_intelligence_agent.py's MAX_RETRIEVAL_ATTEMPTS — a correction loop that
# never terminates is worse than one that gives up and answers from its best-effort context.
DEFAULT_MAX_ATTEMPTS = 2


class Grade(str, Enum):
    """Overall relevance verdict for one retrieval attempt's reranked candidates."""

    CORRECT = "correct"  # every candidate cleared the relevance threshold — use as-is
    AMBIGUOUS = "ambiguous"  # some but not all cleared it — worth rewriting the query and retrying
    INCORRECT = "incorrect"  # none cleared it — the query itself likely needs broadening, not rewording


QueryRewriter = Callable[[str, list[RerankedMatch]], str]


def default_query_rewriter(question: str, candidates: list[RerankedMatch]) -> str:
    """Pseudo-relevance-feedback query expansion: append distinctive terms from the
    *highest-scoring* candidate (even an ambiguous attempt usually has one less-bad candidate)
    that aren't already in the question, on the theory that the best-scoring chunk's own
    vocabulary is the most reliable signal for what the query is actually "near" in the corpus.

    Deliberately not an LLM call — deterministic and offline, same trade-off
    `rag/retrieval/reranker.py`'s model choice documents; `build_crag_graph`'s `query_rewriter`
    parameter is the documented swap-in point for an `agents.llm_gateway.router.complete()`-based
    rewrite later.
    """
    if not candidates:
        return question

    best = max(candidates, key=lambda c: c.rerank_score)
    question_terms = {t.lower() for t in question.split()}
    extra_terms = [
        term
        for term in best.record.text.split()
        if term.lower().strip(".,;:()") not in question_terms and term.isalpha()
    ]
    # Cap at 5 extra terms: enough to nudge BM25/dense retrieval toward the right vocabulary
    # without turning the query into an unrecognizable wall of text.
    extra_terms = extra_terms[:5]
    if not extra_terms:
        return question
    return f"{question} {' '.join(extra_terms)}"


class CragState(TypedDict, total=False):
    """State threaded through the CRAG graph. Mirrors `AgentState`'s shape in
    `customer_intelligence_agent.py` (plain `TypedDict`, `total=False`, nodes return partial
    updates merged by the caller)."""

    question: str
    original_question: str
    top_k: int
    search_top_k: int  # dense_k/bm25_k passed to HybridSearcher.search — widened by broaden_search
    where: dict | None
    attempts: int
    candidates: list[RerankedMatch]
    grade: Grade
    relevant_doc_ids: list[str]
    final_context: list[VectorRecord]
    corrected: bool
    notes: list[str]


@dataclass
class CragResult:
    """Convenience return shape for `run_crag` — the same information as the final `CragState`,
    typed and without the `TypedDict`-vs-dict ambiguity at the call site."""

    final_context: list[VectorRecord]
    grade: Grade
    attempts: int
    corrected: bool
    notes: list[str]


def _build_nodes(
    hybrid_searcher: HybridSearcher,
    reranker: CrossEncoderReranker,
    *,
    relevance_threshold: float,
    max_attempts: int,
    query_rewriter: QueryRewriter,
    rerank_pool_size: int,
):
    def retrieve_and_rerank(state: CragState) -> CragState:
        attempts = state.get("attempts", 0) + 1
        search_top_k = state.get("search_top_k", 10)
        matches = hybrid_searcher.search(
            state["question"],
            top_k=rerank_pool_size,
            dense_k=search_top_k,
            bm25_k=search_top_k,
            where=state.get("where"),
        )
        records = [m.record for m in matches]
        candidates = reranker.rerank(state["question"], records, top_k=state.get("top_k", 3))
        return {**state, "attempts": attempts, "candidates": candidates}

    def grade_documents(state: CragState) -> CragState:
        candidates = state.get("candidates", [])
        relevant = [c for c in candidates if c.rerank_score >= relevance_threshold]

        if not candidates:
            grade = Grade.INCORRECT
        elif len(relevant) == len(candidates):
            grade = Grade.CORRECT
        elif relevant:
            grade = Grade.AMBIGUOUS
        else:
            grade = Grade.INCORRECT

        return {**state, "grade": grade, "relevant_doc_ids": [c.record.id for c in relevant]}

    def rewrite_query(state: CragState) -> CragState:
        rewritten = query_rewriter(state["question"], state.get("candidates", []))
        notes = list(state.get("notes", []))
        notes.append(f"attempt {state.get('attempts', 0)}: ambiguous grade, rewrote query -> {rewritten!r}")
        return {**state, "question": rewritten, "notes": notes}

    def broaden_search(state: CragState) -> CragState:
        # Widen the candidate pool and drop any metadata filter — the CRAG paper's "web search"
        # fallback stands in here for "search the whole local corpus unfiltered, not just the
        # narrowed slice the caller originally asked for."
        notes = list(state.get("notes", []))
        notes.append(f"attempt {state.get('attempts', 0)}: incorrect grade, broadening search (dropped `where` filter)")
        return {
            **state,
            "search_top_k": state.get("search_top_k", 10) * 2,
            "where": None,
            "notes": notes,
        }

    def finalize(state: CragState) -> CragState:
        candidates = state.get("candidates", [])
        relevant_ids = set(state.get("relevant_doc_ids", []))
        relevant_candidates = [c for c in candidates if c.record.id in relevant_ids]
        # If every candidate failed grading even after exhausting attempts, hand back the
        # reranker's best-effort top results rather than an empty context — an honestly-labeled
        # low-confidence answer beats a context-free one (apply_guardrail-style posture:
        # structural honesty over silently doing nothing).
        final_candidates = relevant_candidates or candidates
        notes = list(state.get("notes", []))
        corrected = state.get("attempts", 1) > 1 and state.get("grade") != Grade.INCORRECT
        if not relevant_candidates and candidates:
            notes.append("no candidate cleared the relevance threshold after all attempts — returning best-effort top results")
        return {
            **state,
            "final_context": [c.record for c in final_candidates],
            "corrected": corrected,
            "notes": notes,
        }

    return retrieve_and_rerank, grade_documents, rewrite_query, broaden_search, finalize


def build_crag_graph(
    hybrid_searcher: HybridSearcher,
    reranker: CrossEncoderReranker,
    *,
    relevance_threshold: float = DEFAULT_RELEVANCE_THRESHOLD,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    query_rewriter: QueryRewriter = default_query_rewriter,
    rerank_pool_size: int = 10,
):
    """Compile the CRAG graph against a specific `hybrid_searcher`/`reranker` pair.

    No checkpointer: unlike `customer_intelligence_agent.py`'s human-in-the-loop gate, nothing
    here ever pauses for external input — every `invoke()` runs start-to-finish in one call, so a
    checkpointer would add state-persistence machinery this graph has no use for.
    """
    retrieve_and_rerank, grade_documents, rewrite_query, broaden_search, finalize = _build_nodes(
        hybrid_searcher,
        reranker,
        relevance_threshold=relevance_threshold,
        max_attempts=max_attempts,
        query_rewriter=query_rewriter,
        rerank_pool_size=rerank_pool_size,
    )

    def route_after_grade(state: CragState) -> str:
        if state["grade"] == Grade.CORRECT:
            return "finalize"
        if state.get("attempts", 0) >= max_attempts:
            return "finalize"
        if state["grade"] == Grade.AMBIGUOUS:
            return "rewrite_query"
        return "broaden_search"

    graph = StateGraph(CragState)
    graph.add_node("retrieve_and_rerank", retrieve_and_rerank)
    graph.add_node("grade_documents", grade_documents)
    graph.add_node("rewrite_query", rewrite_query)
    graph.add_node("broaden_search", broaden_search)
    graph.add_node("finalize", finalize)

    graph.set_entry_point("retrieve_and_rerank")
    graph.add_edge("retrieve_and_rerank", "grade_documents")
    graph.add_conditional_edges(
        "grade_documents",
        route_after_grade,
        {
            "finalize": "finalize",
            "rewrite_query": "rewrite_query",
            "broaden_search": "broaden_search",
        },
    )
    graph.add_edge("rewrite_query", "retrieve_and_rerank")
    graph.add_edge("broaden_search", "retrieve_and_rerank")
    graph.add_edge("finalize", END)

    return graph.compile()


def run_crag(
    question: str,
    hybrid_searcher: HybridSearcher,
    reranker: CrossEncoderReranker,
    *,
    top_k: int = 3,
    search_top_k: int = 10,
    where: dict | None = None,
    relevance_threshold: float = DEFAULT_RELEVANCE_THRESHOLD,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    query_rewriter: QueryRewriter = default_query_rewriter,
) -> CragResult:
    """Convenience one-shot entrypoint: build and invoke a CRAG graph for a single question."""
    graph = build_crag_graph(
        hybrid_searcher,
        reranker,
        relevance_threshold=relevance_threshold,
        max_attempts=max_attempts,
        query_rewriter=query_rewriter,
    )
    initial_state: CragState = {
        "question": question,
        "original_question": question,
        "top_k": top_k,
        "search_top_k": search_top_k,
        "where": where,
        "notes": [],
    }
    final_state: dict[str, Any] = graph.invoke(initial_state)
    return CragResult(
        final_context=final_state.get("final_context", []),
        grade=final_state.get("grade", Grade.INCORRECT),
        attempts=final_state.get("attempts", 0),
        corrected=final_state.get("corrected", False),
        notes=final_state.get("notes", []),
    )
