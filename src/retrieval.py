import logging
import warnings
from dataclasses import dataclass

from src.config import RETRIEVAL_K
from src.store import get_vector_store

logger = logging.getLogger(__name__)


@dataclass
class RetrievedChunk:
    content: str
    source_type: str
    score: float
    metadata: dict


def retrieve_context(question: str, course_id: int, k: int = RETRIEVAL_K) -> list[RetrievedChunk]:
    vector_store = get_vector_store(course_id)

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
        results = vector_store.similarity_search_with_relevance_scores(question, k=k)

    chunks = []
    for doc, score in results:
        chunks.append(
            RetrievedChunk(
                content=doc.page_content,
                source_type=doc.metadata.get("source_type", "unknown"),
                score=score,
                metadata=doc.metadata,
            )
        )

    logger.info(
        f"Retrieved {len(chunks)} chunks for question '{question[:50]}...' "
        f"(course {course_id})"
    )
    return chunks


def has_course_data(course_id: int) -> bool:
    """Check whether any chunks are stored for a course without loading them all."""
    try:
        vector_store = get_vector_store(course_id)
        existing = vector_store.get(limit=1)
        return bool(existing and existing["ids"])
    except Exception as e:
        logger.warning(f"Could not check stored data for course {course_id}: {e}")
        return False
