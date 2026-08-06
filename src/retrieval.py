import logging
import warnings
from dataclasses import dataclass

from langchain_core.documents import Document

from src.config import CANDIDATE_K, RERANK_ENABLED, RETRIEVAL_K
from src.ranking import rerank
from src.store import get_vector_store
from src.tenancy import DEFAULT_TENANT, registry

logger = logging.getLogger(__name__)


@dataclass
class RetrievedChunk:
    content: str
    source_type: str
    score: float
    metadata: dict


def _to_chunk(document: Document, score: float) -> RetrievedChunk:
    return RetrievedChunk(
        content=document.page_content,
        source_type=document.metadata.get("source_type", "unknown"),
        score=score,
        metadata=document.metadata,
    )


def _dense_search(
    question: str, course_id: int, k: int, tenant: str = DEFAULT_TENANT
) -> list[tuple[Document, float]]:
    vector_store = get_vector_store(course_id, tenant)

    with warnings.catch_warnings():
        # LangChain warns when a relevance score falls outside 0 to 1. With cosine
        # the score is a similarity in the range -1 to 1, so a chunk that is
        # genuinely unrelated to the question scores slightly negative and the
        # warning is a false alarm. See src/store.py for why cosine is required.
        warnings.filterwarnings(
            "ignore",
            message="Relevance scores must be between 0 and 1",
            category=UserWarning,
        )
        return vector_store.similarity_search_with_relevance_scores(question, k=k)


def retrieve_context(
    question: str,
    course_id: int,
    k: int = RETRIEVAL_K,
    tenant: str = DEFAULT_TENANT,
) -> list[RetrievedChunk]:
    """Find the chunks most likely to answer a question.

    Dense search casts a wide net, then a cross encoder reorders what it found.
    Reranking is switchable so the evaluation harness can attribute the gain, and
    so a deployment that cannot afford the extra CPU can turn it off.

    The reported score is whatever ranked the results last: a reranker
    probability when reranking is on, otherwise a cosine similarity.
    """
    candidate_k = max(CANDIDATE_K, k) if RERANK_ENABLED else k

    dense_results = _dense_search(question, course_id, candidate_k, tenant)
    registry.touch(tenant, course_id)

    if RERANK_ENABLED:
        ranked = rerank(question, [doc for doc, _ in dense_results], k)
        stage = "dense -> rerank"
    else:
        ranked = dense_results[:k]
        stage = "dense"

    chunks = [_to_chunk(doc, score) for doc, score in ranked]

    logger.info(
        f"Retrieved {len(chunks)} chunks for '{question[:50]}...' "
        f"(course {course_id}, {stage})"
    )
    return chunks


def has_course_data(course_id: int, tenant: str = DEFAULT_TENANT) -> bool:
    """Check whether any chunks are stored for a course without loading them all."""
    try:
        vector_store = get_vector_store(course_id, tenant)
        existing = vector_store.get(limit=1)
        return bool(existing and existing["ids"])
    except Exception as e:
        logger.warning(f"Could not check stored data for course {course_id}: {e}")
        return False
