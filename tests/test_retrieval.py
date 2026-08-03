from unittest.mock import MagicMock, patch

from langchain_core.documents import Document

from src.retrieval import has_course_data, retrieve_context


def _store_returning(pairs):
    store = MagicMock()
    store.similarity_search_with_relevance_scores.return_value = pairs
    return store


@patch("src.retrieval.RERANK_ENABLED", False)
@patch("src.retrieval.get_vector_store")
def test_retrieve_context_maps_results(mock_get_store):
    mock_get_store.return_value = _store_returning(
        [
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
    )

    chunks = retrieve_context("When is the midterm?", course_id=1)

    assert len(chunks) == 2
    assert chunks[0].content == "Midterm exam: March 15, 2026"
    assert chunks[0].source_type == "syllabus"
    assert chunks[0].score == 0.91
    assert chunks[0].metadata["course_id"] == 1
    assert chunks[1].source_type == "assignment"


@patch("src.retrieval.RERANK_ENABLED", False)
@patch("src.retrieval.get_vector_store")
def test_retrieve_context_missing_source_type_defaults_to_unknown(mock_get_store):
    mock_get_store.return_value = _store_returning(
        [(Document(page_content="Some text", metadata={}), 0.5)]
    )

    assert retrieve_context("anything", course_id=1)[0].source_type == "unknown"


@patch("src.retrieval.RERANK_ENABLED", False)
@patch("src.retrieval.get_vector_store")
def test_without_reranking_only_k_chunks_are_fetched(mock_get_store):
    store = _store_returning([])
    mock_get_store.return_value = store

    retrieve_context("question", course_id=7, k=3)

    store.similarity_search_with_relevance_scores.assert_called_once_with("question", k=3)


@patch("src.retrieval.CANDIDATE_K", 20)
@patch("src.retrieval.RERANK_ENABLED", True)
@patch("src.retrieval.rerank")
@patch("src.retrieval.get_vector_store")
def test_reranking_widens_the_dense_search(mock_get_store, mock_rerank):
    """The cross encoder can only promote a chunk that dense search surfaced, so
    the candidate set has to be wider than the number of results wanted."""
    store = _store_returning([])
    mock_get_store.return_value = store
    mock_rerank.return_value = []

    retrieve_context("question", course_id=7, k=3)

    store.similarity_search_with_relevance_scores.assert_called_once_with("question", k=20)


@patch("src.retrieval.RERANK_ENABLED", True)
@patch("src.retrieval.rerank")
@patch("src.retrieval.get_vector_store")
def test_reranker_decides_final_order_and_score(mock_get_store, mock_rerank):
    weak = Document(page_content="Course description", metadata={"source_type": "syllabus"})
    strong = Document(page_content="Midterm: March 11", metadata={"source_type": "syllabus"})

    # Dense search prefers the description, which is the failure this stage fixes.
    mock_get_store.return_value = _store_returning([(weak, 0.42), (strong, 0.31)])
    mock_rerank.return_value = [(strong, 0.97), (weak, 0.10)]

    chunks = retrieve_context("When is the midterm?", course_id=1, k=2)

    assert [c.content for c in chunks] == ["Midterm: March 11", "Course description"]
    # The reported score comes from the stage that ranked last.
    assert chunks[0].score == 0.97

    question, documents, k = mock_rerank.call_args.args
    assert question == "When is the midterm?"
    assert documents == [weak, strong]
    assert k == 2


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
