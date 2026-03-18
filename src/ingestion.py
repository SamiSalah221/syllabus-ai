import logging

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

from src.canvas_client import SyllabusData, get_syllabus
from src.config import CHUNK_OVERLAP, CHUNK_SIZE, DATA_DIR, EMBEDDING_MODEL

logger = logging.getLogger(__name__)


def _get_embeddings() -> HuggingFaceEmbeddings:
    return HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)


def _get_vector_store(course_id: int) -> Chroma:
    return Chroma(
        collection_name=f"course_{course_id}",
        embedding_function=_get_embeddings(),
        persist_directory=str(DATA_DIR / "chroma"),
    )


def _build_documents(syllabus: SyllabusData) -> list[Document]:
    documents = []

    if syllabus.syllabus_text:
        documents.append(
            Document(
                page_content=syllabus.syllabus_text,
                metadata={
                    "course_id": syllabus.course_id,
                    "source_type": "syllabus",
                    "course_name": syllabus.course_name,
                },
            )
        )

    for assignment in syllabus.assignments:
        parts = [f"Assignment: {assignment['name']}"]
        if assignment.get("due_at"):
            parts.append(f"Due: {assignment['due_at']}")
        if assignment.get("points_possible"):
            parts.append(f"Points: {assignment['points_possible']}")
        if assignment.get("description"):
            parts.append(f"Description: {assignment['description']}")

        documents.append(
            Document(
                page_content="\n".join(parts),
                metadata={
                    "course_id": syllabus.course_id,
                    "source_type": "assignment",
                    "assignment_name": assignment["name"],
                    "course_name": syllabus.course_name,
                },
            )
        )

    return documents


def _chunk_documents(documents: list[Document]) -> list[Document]:
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
        separators=["\n\n", "\n", ". ", " ", ""],
    )
    return splitter.split_documents(documents)


def ingest_course(course_id: int) -> int:
    logger.info(f"Ingesting course {course_id}")

    syllabus = get_syllabus(course_id)
    if not syllabus.syllabus_text and not syllabus.assignments:
        logger.warning(f"No syllabus content found for course {course_id}")
        return 0

    documents = _build_documents(syllabus)
    chunks = _chunk_documents(documents)

    logger.info(f"Created {len(chunks)} chunks from {len(documents)} documents")

    vector_store = _get_vector_store(course_id)

    # Clear existing data for this course before re-ingesting
    try:
        existing = vector_store.get()
        if existing and existing["ids"]:
            vector_store.delete(ids=existing["ids"])
    except Exception:
        pass

    vector_store.add_documents(chunks)

    logger.info(f"Successfully ingested {len(chunks)} chunks for course {course_id}")
    return len(chunks)


def ingest_from_text(course_id: int, course_name: str, syllabus_text: str) -> int:
    """Ingest syllabus from raw text (for demo/testing without Canvas)."""
    syllabus = SyllabusData(
        course_id=course_id,
        course_name=course_name,
        syllabus_text=syllabus_text,
        assignments=[],
    )

    documents = _build_documents(syllabus)
    chunks = _chunk_documents(documents)

    vector_store = _get_vector_store(course_id)

    try:
        existing = vector_store.get()
        if existing and existing["ids"]:
            vector_store.delete(ids=existing["ids"])
    except Exception:
        pass

    vector_store.add_documents(chunks)
    return len(chunks)
