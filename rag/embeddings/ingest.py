"""End-to-end local ingestion: `data/documents/*.md` -> Docling chunks -> embeddings -> ChromaDB.

Orchestration only: calls `rag.parsing.load_and_parse_documents` (which itself calls
`DoclingDocumentParser`), embeds the resulting chunks with `LocalEmbedder`, and upserts them into
`rag/local_stack/vector_store.py`'s `ChromaVectorStore`. No parsing or embedding logic lives here
— this module wires the three existing pieces together, per ADR-011 / ARCHITECTURE.md §1.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, overload

from rag.embeddings.embedder import LocalEmbedder
from rag.local_stack.document_parser import DocumentChunk
from rag.local_stack.vector_store import ChromaVectorStore, VectorRecord, VectorStore
from rag.parsing.load_documents import DEFAULT_DOCUMENTS_DIR, load_and_parse_documents

DEFAULT_PERSIST_DIR = str(Path(__file__).resolve().parents[2] / "data" / "rag" / "chroma")


@overload
def ingest_documents(
    documents_dir: str | Path = ...,
    *,
    persist_directory: str = ...,
    embedder: LocalEmbedder | None = ...,
    vector_store: VectorStore | None = ...,
    return_records: Literal[False] = ...,
) -> tuple[VectorStore, int]: ...


@overload
def ingest_documents(
    documents_dir: str | Path = ...,
    *,
    persist_directory: str = ...,
    embedder: LocalEmbedder | None = ...,
    vector_store: VectorStore | None = ...,
    return_records: Literal[True],
) -> tuple[VectorStore, int, list[VectorRecord]]: ...


def ingest_documents(
    documents_dir: str | Path = DEFAULT_DOCUMENTS_DIR,
    *,
    persist_directory: str = DEFAULT_PERSIST_DIR,
    embedder: LocalEmbedder | None = None,
    vector_store: VectorStore | None = None,
    return_records: bool = False,
) -> tuple[VectorStore, int] | tuple[VectorStore, int, list[VectorRecord]]:
    """Parse every policy document, embed its chunks, and upsert them into the vector store.

    Args:
        documents_dir: directory holding the source Markdown documents.
        persist_directory: on-disk path the Chroma client persists to (ignored if
            `vector_store` is passed in directly, e.g. by the evaluation harness).
        embedder: injected embedding function; defaults to a fresh `LocalEmbedder`.
        vector_store: injected vector store; defaults to a fresh `ChromaVectorStore` at
            `persist_directory`.
        return_records: when True, also return the list of `VectorRecord`s that were upserted —
            `rag/retrieval/hybrid_search.py::build_hybrid_searcher` needs these to build its BM25
            index over the *same* corpus the dense store holds, without re-parsing documents.
            Default False keeps the original 2-tuple return for existing callers
            (`rag/evaluation/precision_at_k.py`).

    Returns:
        `(vector_store, chunk_count)`, or `(vector_store, chunk_count, records)` if
        `return_records=True` — the populated store, how many chunks were indexed, and
        (optionally) the records themselves.
    """
    embedder = embedder or LocalEmbedder()
    store = vector_store or ChromaVectorStore(persist_directory=persist_directory, embedding_fn=embedder)

    parsed = load_and_parse_documents(documents_dir)
    all_chunks: list[DocumentChunk] = [chunk for chunks in parsed.values() for chunk in chunks]
    if not all_chunks:
        return (store, 0, []) if return_records else (store, 0)

    embeddings = embedder([chunk.text for chunk in all_chunks])
    records = [
        VectorRecord(
            id=chunk.chunk_id,
            text=chunk.text,
            embedding=embedding,
            metadata={
                "doc_type": chunk.metadata.get("doc_type", ""),
                "section": chunk.metadata.get("section", ""),
                "kind": chunk.kind,
                "source_path": chunk.source_path,
            },
        )
        for chunk, embedding in zip(all_chunks, embeddings)
    ]
    store.upsert(records)
    if return_records:
        return store, len(records), records
    return store, len(records)


if __name__ == "__main__":
    vector_store, count = ingest_documents()
    print(f"Ingested {count} chunks into {DEFAULT_PERSIST_DIR}")
