import logging
from dataclasses import dataclass

from langchain_chroma import Chroma
from langchain_huggingface import HuggingFaceEmbeddings

from src.config import DATA_DIR, EMBEDDING_MODEL, RETRIEVAL_K

logger = logging.getLogger(__name__)


@dataclass
class RetrievedChunk:
    content: str
    source_type: str
    score: float
    metadata: dict


def _get_embeddings() -> HuggingFaceEmbeddings:
    return HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)


def _get_vector_store(course_id: int) -> Chroma:
    return Chroma(
        collection_name=f"course_{course_id}",
        embedding_function=_get_embeddings(),
        persist_directory=str(DATA_DIR / "chroma"),
    )


def retrieve_context(question: str, course_id: int, k: int = RETRIEVAL_K) -> list[RetrievedChunk]:
    vector_store = _get_vector_store(course_id)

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
    try:
        vector_store = _get_vector_store(course_id)
        existing = vector_store.get()
        return bool(existing and existing["ids"])
    except Exception:
        return False
