"""Shared vector store and embedding model access.

The embedding model is expensive to construct (it loads a sentence-transformers
model into memory), so it is built once and reused for the lifetime of the
process. Both ingestion and retrieval go through here so they can never drift
apart on collection naming or model choice.
"""

import logging
from functools import lru_cache

from langchain_chroma import Chroma
from langchain_huggingface import HuggingFaceEmbeddings

from src.config import DATA_DIR, EMBEDDING_MODEL

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_embeddings() -> HuggingFaceEmbeddings:
    """Return the process-wide embedding model, loading it on first use."""
    logger.info(f"Loading embedding model: {EMBEDDING_MODEL}")
    return HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)


def collection_name(course_id: int) -> str:
    return f"course_{course_id}"


@lru_cache(maxsize=None)
def get_vector_store(course_id: int) -> Chroma:
    """Return the Chroma collection for one course.

    Cached per course on purpose. Constructing a Chroma object opens a client over
    the persist directory, and two clients over the same directory in one process
    do not reliably see each other's writes: querying a collection that another
    instance has just written can fail with "Error creating hnsw segment reader:
    Nothing found on disk". Sharing one instance also avoids rebuilding a client
    on every request.

    Call reset_stores() after deleting the persist directory, otherwise the cached
    instance points at files that no longer exist.

    The collection is created with cosine distance on purpose. Chroma defaults to
    squared L2, and LangChain then converts distances with
    `1 - distance / sqrt(2)`, which returns NEGATIVE relevance scores once the
    distance exceeds sqrt(2). Sentence-transformer embeddings are meant to be
    compared with cosine similarity anyway, so cosine gives both correct ranking
    and scores that are meaningful to show in the UI.

    Note: Chroma stores the metric at collection creation time. Collections
    created before this setting existed keep squared L2 and must be re-ingested.
    """
    return Chroma(
        collection_name=collection_name(course_id),
        embedding_function=get_embeddings(),
        persist_directory=str(DATA_DIR / "chroma"),
        collection_metadata={"hnsw:space": "cosine"},
    )


def reset_stores() -> None:
    """Drop cached collections. Required after the persist directory is removed."""
    get_vector_store.cache_clear()
