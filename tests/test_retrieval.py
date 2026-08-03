from unittest.mock import MagicMock, patch

from langchain_core.documents import Document

from src.retrieval import has_course_data, retrieve_context


@patch("src.retrieval.get_vector_store")
def test_retrieve_context_maps_results(mock_get_store):
    store = MagicMock()
    store.similarity_search_with_relevance_scores.return_value = [
        (
            Document(
                page_content="Midterm exam: March 15, 2026",
                metadata={"source_type": "syllabus", "course_id": 1},
            ),
            0.91,
        ),
        (
            Document(
                page_content="Assignment: Homework 1",
                metadata={"source_type": "assignment", "course_id": 1},
            ),
            0.72,
        ),
    ]
    mock_get_store.return_value = store

    chunks = retrieve_context("When is the midterm?", course_id=1)

    assert len(chunks) == 2
    assert chunks[0].content == "Midterm exam: March 15, 2026"
    assert chunks[0].source_type == "syllabus"
    assert chunks[0].score == 0.91
    assert chunks[0].metadata["course_id"] == 1
    assert chunks[1].source_type == "assignment"


@patch("src.retrieval.get_vector_store")
def test_retrieve_context_missing_source_type_defaults_to_unknown(mock_get_store):
    store = MagicMock()
    store.similarity_search_with_relevance_scores.return_value = [
        (Document(page_content="Some text", metadata={}), 0.5)
    ]
    mock_get_store.return_value = store

    chunks = retrieve_context("anything", course_id=1)

    assert chunks[0].source_type == "unknown"


@patch("src.retrieval.get_vector_store")
def test_retrieve_context_passes_k_through(mock_get_store):
    store = MagicMock()
    store.similarity_search_with_relevance_scores.return_value = []
    mock_get_store.return_value = store

    retrieve_context("question", course_id=7, k=3)

    store.similarity_search_with_relevance_scores.assert_called_once_with("question", k=3)


@patch("src.retrieval.get_vector_store")
def test_has_course_data_true(mock_get_store):
    store = MagicMock()
    store.get.return_value = {"ids": ["chunk-1"]}
    mock_get_store.return_value = store

    assert has_course_data(1) is True
    # Existence checks must not pull the whole collection into memory.
    store.get.assert_called_once_with(limit=1)


@patch("src.retrieval.get_vector_store")
def test_has_course_data_false_when_empty(mock_get_store):
    store = MagicMock()
    store.get.return_value = {"ids": []}
    mock_get_store.return_value = store

    assert has_course_data(1) is False


@patch("src.retrieval.get_vector_store")
def test_has_course_data_false_on_error(mock_get_store):
    mock_get_store.side_effect = RuntimeError("collection missing")

    assert has_course_data(999) is False
