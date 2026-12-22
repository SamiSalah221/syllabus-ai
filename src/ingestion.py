import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from src.canvas_client import SyllabusData, get_syllabus
from src.config import CHUNK_OVERLAP, CHUNK_SIZE
from src.llm import ProviderBusy
from src.merge import due_phrase
from src.store import get_vector_store
from src.tenancy import DEFAULT_TENANT, evict_overflow, registry

if TYPE_CHECKING:
    from src.extraction import CourseSummary

logger = logging.getLogger(__name__)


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
        # A row with no name is not an assignment anybody can be told about, and
        # one malformed row must not lose the syllabus it arrived with. Clients
        # send these from a Canvas API that varies by instance, so this is a
        # question of when rather than whether.
        name = str(assignment.get("name") or assignment.get("title") or "").strip()
        if not name:
            continue

        parts = [f"Assignment: {name}"]
        # The chat model reads this, so it gets the student's local day in words
        # whenever the browser sent one, never the UTC instant beside it.
        due = due_phrase(assignment) or assignment.get("due_at")
        if due:
            parts.append(f"Due: {due}")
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
                    "assignment_name": name,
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


def _replace_course_chunks(
    course_id: int, chunks: list[Document], tenant: str = DEFAULT_TENANT
) -> int:
    """Replace all stored chunks for one course with the given chunks."""
    vector_store = get_vector_store(course_id, tenant)

    # Clear existing data for this course before re-ingesting
    try:
        existing = vector_store.get()
        if existing and existing["ids"]:
            vector_store.delete(ids=existing["ids"])
    except Exception as e:
        logger.warning(f"Could not clear existing chunks for course {course_id}: {e}")

    vector_store.add_documents(chunks)

    registry.touch(tenant, course_id)
    evict_overflow()

    logger.info(f"Successfully ingested {len(chunks)} chunks for course {course_id}")
    return len(chunks)


def ingest_course(course_id: int, tenant: str = DEFAULT_TENANT) -> int:
    logger.info(f"Ingesting course {course_id}")

    syllabus = get_syllabus(course_id)
    if not syllabus.syllabus_text and not syllabus.assignments:
        logger.warning(f"No syllabus content found for course {course_id}")
        return 0

    documents = _build_documents(syllabus)
    chunks = _chunk_documents(documents)

    logger.info(f"Created {len(chunks)} chunks from {len(documents)} documents")

    count = _replace_course_chunks(course_id, chunks, tenant)
    try:
        _summarize(course_id, syllabus.course_name, syllabus.syllabus_text, tenant)
    except ProviderBusy as busy:
        logger.warning(f"Facts for course {course_id} not extracted: {busy}")
    return count


def chunk_syllabus_text(
    course_id: int,
    course_name: str,
    syllabus_text: str,
    assignments: list[dict] | None = None,
) -> list[Document]:
    """Turn raw syllabus text into the chunks that would be stored for it.

    Exposed so the evaluation harness can build alternative indexes using exactly
    the chunking that production uses, rather than reimplementing it.
    """
    syllabus = SyllabusData(
        course_id=course_id,
        course_name=course_name,
        syllabus_text=syllabus_text,
        assignments=assignments or [],
    )
    return _chunk_documents(_build_documents(syllabus))


def _summarize(
    course_id: int,
    course_name: str,
    syllabus_text: str,
    tenant: str = DEFAULT_TENANT,
) -> "CourseSummary | None":
    """Extract structured facts, never letting a failure break ingestion."""
    if not syllabus_text.strip():
        return None

    # Imported here so that ingesting does not require an LLM provider to be
    # importable, which keeps the retrieval evals free of that dependency.
    from src.extraction import extract_and_save

    return extract_and_save(course_id, course_name, syllabus_text, tenant)


def ingest_from_text(
    course_id: int,
    course_name: str,
    syllabus_text: str,
    summarize: bool = True,
    tenant: str = DEFAULT_TENANT,
    assignments: list[dict] | None = None,
    summary: "CourseSummary | None" = None,
    on_busy: Callable[[ProviderBusy], None] | None = None,
) -> int:
    """Ingest syllabus from raw text (for demo/testing without Canvas).

    `summarize` is off in the evaluation harness, which measures retrieval and
    should not spend an LLM call per syllabus.

    `summary` is how a client hands back facts this server already extracted
    once. A hosted deployment scales to zero and loses its vector store, so
    clients re-ingest from their own copy; re-extracting facts that have not
    changed would spend an LLM call for nothing. When a summary is supplied it
    is stored as given and no model is called.

    `on_busy` hears about a rate limited provider. The text is indexed by then,
    so a caller that does not care loses only the facts.
    """
    chunks = chunk_syllabus_text(course_id, course_name, syllabus_text, assignments)
    count = _replace_course_chunks(course_id, chunks, tenant)

    stored = summary
    if stored is None and summarize:
        try:
            stored = _summarize(course_id, course_name, syllabus_text, tenant)
        except ProviderBusy as busy:
            logger.warning(f"Facts for course {course_id} not extracted: {busy}")
            if on_busy:
                on_busy(busy)

    if stored is not None:
        _apply_scraped_dates(stored, assignments, tenant)
    elif summary is not None:
        from src.extraction import save_summary

        save_summary(summary, tenant)

    return count


def _apply_scraped_dates(
    summary: "CourseSummary", assignments: list[dict] | None, tenant: str
) -> None:
    """Fold Canvas's own due dates into the stored facts, and persist.

    Canvas holds a real timestamp for every assignment. A date read off that
    record is exact, while a date the model found in a sentence is a reading. So
    the scraped ones win and extraction fills what Canvas does not know about:
    exams described only in prose, holidays, withdrawal deadlines.
    """
    from src.extraction import KeyDate, save_summary
    from src.merge import dates_from_assignments, merge_key_dates

    scraped = dates_from_assignments(assignments or [])

    if scraped:
        extracted = [d.model_dump() for d in summary.key_dates]
        merged = merge_key_dates(scraped, extracted)
        summary.key_dates = [KeyDate(**d) for d in merged]
        logger.info(
            f"Course {summary.course_id}: {len(scraped)} dates from Canvas, "
            f"{len(summary.key_dates)} after merging with extraction"
        )

    save_summary(summary, tenant)
