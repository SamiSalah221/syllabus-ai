import logging
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from langchain_chroma import Chroma
from langchain_core.documents import Document

from src.config import (
    CANDIDATE_K,
    MAX_COURSES,
    MULTI_CANDIDATE_K,
    RERANK_ENABLED,
    RETRIEVAL_K,
)
from src.ranking import rerank
from src.store import get_embeddings, get_vector_store, reopen_chroma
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


_Found = TypeVar("_Found")


def _read_store(course_id: int, tenant: str, read: Callable[[Chroma], _Found]) -> _Found:
    """Query one collection, reopening Chroma if it cannot see what was written.

    A process that has just written several collections can fail to read one back
    with "Error creating hnsw segment reader". Waiting does not help and reopening
    did every time it was tried: 12 failures out of 12 over 120 collections. Only
    that error is retried, once.
    """
    try:
        return read(get_vector_store(course_id, tenant))
    except Exception as err:
        if "hnsw segment reader" not in str(err):
            raise
        logger.warning(
            f"{type(err).__name__} reading course {course_id}, reopening Chroma: {err}"
        )
        reopen_chroma()
        return read(get_vector_store(course_id, tenant))


def _dense_search(
    question: str, course_id: int, k: int, tenant: str = DEFAULT_TENANT
) -> list[tuple[Document, float]]:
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
        return _read_store(
            course_id,
            tenant,
            lambda store: store.similarity_search_with_relevance_scores(question, k=k),
        )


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
        f"Retrieved {len(chunks)} chunks (course {course_id}, {stage})"
    )
    return chunks


@dataclass(frozen=True)
class CourseScope:
    """One course of a question that spans several, with where it is stored."""

    course_id: int
    course_name: str
    tenant: str


def candidates_per_course(courses: int) -> int:
    """An equal share of the pool, never none, never more than one course alone gets."""
    return max(1, min(CANDIDATE_K, MULTI_CANDIDATE_K // courses))


def passages_for(courses: int) -> int:
    """How many passages a question over this many courses is answered from.

    At least one per course, because the model is asked which courses do not
    mention something, and a course with no passage in front of it would be
    reported as silent when nobody had looked.
    """
    return max(RETRIEVAL_K, min(courses + 3, MAX_COURSES))


def retrieve_across(question: str, courses: list[CourseScope]) -> list[RetrievedChunk]:
    """Gather candidates course by course, then rank them all together once."""
    # Embedded once: the same question fifteen times over is wasted CPU.
    embedding = get_embeddings().embed_query(question)
    per_course = candidates_per_course(len(courses))

    pool: list[tuple[Document, float]] = []
    for position, course in enumerate(courses):
        found = _read_store(
            course.course_id,
            course.tenant,
            lambda store: store.similarity_search_by_vector_with_relevance_scores(
                embedding, k=per_course
            ),
        )
        registry.touch(course.tenant, course.course_id)
        for document, distance in found:
            # The name comes from this request rather than from what was stored,
            # so the label matches what the student sees today. The position is
            # what tells apart one course id on two Canvas hosts.
            metadata = {
                **document.metadata,
                "course_id": course.course_id,
                "course_name": course.course_name,
                "position": position,
            }
            labelled = Document(page_content=document.page_content, metadata=metadata)
            # A cosine distance. One minus it is what the single course path reports.
            pool.append((labelled, 1.0 - distance))

    if RERANK_ENABLED:
        ranked = rerank(question, [doc for doc, _ in pool], len(pool))
    else:
        ranked = sorted(pool, key=lambda pair: pair[1], reverse=True)

    chosen = _cover_every_course(ranked, passages_for(len(courses)))
    logger.info(
        f"Retrieved {len(chosen)} chunks from {len(courses)} courses "
        f"out of {len(pool)} candidates"
    )
    return [_to_chunk(doc, score) for doc, score in chosen]


def _cover_every_course(
    ranked: list[tuple[Document, float]], k: int
) -> list[tuple[Document, float]]:
    """Each course's best passage, then the best of what is left, in ranked order."""
    best: dict[int, int] = {}
    for index, (document, _) in enumerate(ranked):
        best.setdefault(document.metadata["position"], index)

    keep = set(best.values())
    for index in range(len(ranked)):
        if len(keep) >= k:
            break
        keep.add(index)

    return [ranked[index] for index in sorted(keep)]


def has_course_data(course_id: int, tenant: str = DEFAULT_TENANT) -> bool:
    """Check whether any chunks are stored for a course without loading them all."""
    try:
        vector_store = get_vector_store(course_id, tenant)
        existing = vector_store.get(limit=1)
        return bool(existing and existing["ids"])
    except Exception as e:
        logger.warning(f"Could not check stored data for course {course_id}: {e}")
        return False
