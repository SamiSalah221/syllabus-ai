"""Shared vector store and embedding model access.

The embedding model is expensive to construct (it loads a sentence-transformers
model into memory), so it is built once and reused for the lifetime of the
process. Both ingestion and retrieval go through here so they can never drift
apart on collection naming or model choice.
"""

import logging
import threading
from functools import lru_cache

from langchain_chroma import Chroma
from langchain_huggingface import HuggingFaceEmbeddings

from src.config import DATA_DIR, EMBEDDING_MODEL
from src.tenancy import DEFAULT_TENANT

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_embeddings() -> HuggingFaceEmbeddings:
    """Return the process-wide embedding model, loading it on first use."""
    logger.info(f"Loading embedding model: {EMBEDDING_MODEL}")
    return HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)


def collection_name(course_id: int, tenant: str = DEFAULT_TENANT) -> str:
    """The Chroma collection holding one course for one namespace.

    The default namespace keeps the original naming so local vector stores, the
    evaluation harness, and the bundled demo corpus did not have to be rebuilt
    when tenancy arrived. Chroma requires 3 to 63 characters of alphanumerics,
    underscores, and hyphens, starting and ending alphanumeric, which the
    prefixed form satisfies at 25 characters.
    """
    if tenant == DEFAULT_TENANT:
        return f"course_{course_id}"
    return f"t{tenant}_c{course_id}"


# One Chroma wrapper per collection, for the lifetime of the process. Two clients
# over the same persist directory do not reliably see each other's writes:
# querying a collection another instance just wrote can fail with "Error creating
# hnsw segment reader: Nothing found on disk". A plain dict rather than lru_cache
# because deleting one collection has to evict exactly one entry.
_stores: dict[tuple[str, int], Chroma] = {}
_stores_lock = threading.Lock()


def get_vector_store(course_id: int, tenant: str = DEFAULT_TENANT) -> Chroma:
    """Return the Chroma collection for one course in one namespace.

    Call reset_stores() after deleting the persist directory, otherwise the
    cached instance points at files that no longer exist.

    The collection is created with cosine distance on purpose. Chroma defaults to
    squared L2, and LangChain then converts distances with
    `1 - distance / sqrt(2)`, which returns NEGATIVE relevance scores once the
    distance exceeds sqrt(2). Sentence-transformer embeddings are meant to be
    compared with cosine similarity anyway, so cosine gives both correct ranking
    and scores that are meaningful to show in the UI.

    Note: Chroma stores the metric at collection creation time. Collections
    created before this setting existed keep squared L2 and must be re-ingested.
    """
    key = (tenant, course_id)

    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            store = Chroma(
                collection_name=collection_name(course_id, tenant),
                embedding_function=get_embeddings(),
                persist_directory=str(DATA_DIR / "chroma"),
                collection_metadata={"hnsw:space": "cosine"},
            )
            _stores[key] = store

    return store


def delete_course(course_id: int, tenant: str = DEFAULT_TENANT) -> None:
    """Drop a course's collection and the cached wrapper pointing at it.

    Both halves matter. Deleting the collection while a wrapper survives leaves
    an object whose underlying collection no longer exists, and the next query
    through it fails in a way that looks like the segment reader bug rather than
    like the deliberate delete it actually was.
    """
    with _stores_lock:
        store = _stores.pop((tenant, course_id), None)

    if store is None:
        store = Chroma(
            collection_name=collection_name(course_id, tenant),
            embedding_function=get_embeddings(),
            persist_directory=str(DATA_DIR / "chroma"),
            collection_metadata={"hnsw:space": "cosine"},
        )

    store.delete_collection()
    logger.info(f"Deleted collection {collection_name(course_id, tenant)}")


def reset_stores() -> None:
    """Drop cached collections. Required after the persist directory is removed."""
    with _stores_lock:
        _stores.clear()


def reopen_chroma() -> None:
    """Drop every cached Chroma client so reads start from committed state.

    Reading a collection in the same process that just wrote it intermittently
    fails with "Error creating hnsw segment reader: Nothing found on disk", and
    the failure persists for that process no matter how many times the query is
    retried. A brand new process always reads the same data correctly, so the
    fix is to make the reader look like a new process: Chroma caches a system per
    persist path, and dropping that cache along with our own handles forces the
    index to be opened fresh from disk.

    Anything that writes a batch of collections and then serves reads from them
    has to call this. That is the evaluation harness and, less obviously, the
    demo preload: it indexes five syllabi at startup and the same process then
    answers questions about them. Without this roughly one of the five came back
    as a 500 for the entire life of the container.
    """
    try:
        from chromadb.api.shared_system_client import SharedSystemClient

        SharedSystemClient.clear_system_cache()
    except Exception as e:  # pragma: no cover - depends on chromadb internals
        logger.warning(f"Could not clear the Chroma system cache: {e}")

    reset_stores()
