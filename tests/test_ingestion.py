from src.canvas_client import SyllabusData
from src.ingestion import _build_documents, _chunk_documents


def test_build_documents_syllabus_only():
    syllabus = SyllabusData(
        course_id=1,
        course_name="Test Course",
        syllabus_text="This is the syllabus content. It has important policies.",
        assignments=[],
    )
    docs = _build_documents(syllabus)
    assert len(docs) == 1
    assert docs[0].metadata["source_type"] == "syllabus"
    assert docs[0].metadata["course_id"] == 1


def test_build_documents_with_assignments():
    syllabus = SyllabusData(
        course_id=1,
        course_name="Test Course",
        syllabus_text="Syllabus text here.",
        assignments=[
            {
                "name": "Homework 1",
                "due_at": "2026-02-15T23:59:00Z",
                "description": "Complete exercises 1-10",
                "points_possible": 100,
            },
            {
                "name": "Midterm Exam",
                "due_at": "2026-03-15T14:00:00Z",
                "description": "",
                "points_possible": 200,
            },
        ],
    )
    docs = _build_documents(syllabus)
    assert len(docs) == 3  # 1 syllabus + 2 assignments
    assert docs[1].metadata["source_type"] == "assignment"
    assert "Homework 1" in docs[1].page_content


def test_build_documents_empty_syllabus():
    syllabus = SyllabusData(
        course_id=1,
        course_name="Test Course",
        syllabus_text="",
        assignments=[],
    )
    docs = _build_documents(syllabus)
    assert len(docs) == 0


def test_chunk_documents_small():
    syllabus = SyllabusData(
        course_id=1,
        course_name="Test Course",
        syllabus_text="Short syllabus.",
        assignments=[],
    )
    docs = _build_documents(syllabus)
    chunks = _chunk_documents(docs)
    assert len(chunks) >= 1
    assert chunks[0].metadata["course_id"] == 1


def test_chunk_documents_long():
    long_text = "This is a sentence about course policy. " * 200
    syllabus = SyllabusData(
        course_id=1,
        course_name="Test Course",
        syllabus_text=long_text,
        assignments=[],
    )
    docs = _build_documents(syllabus)
    chunks = _chunk_documents(docs)
    # Long text should produce multiple chunks
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(chunk.page_content) <= 1200  # chunk_size + some tolerance
