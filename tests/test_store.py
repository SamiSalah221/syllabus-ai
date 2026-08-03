from unittest.mock import patch

import pytest

from src.store import collection_name, get_embeddings, get_vector_store, reset_stores


@pytest.fixture(autouse=True)
def clear_store_cache():
    """Collections are cached per course, so each test needs a clean slate."""
    reset_stores()
    yield
    reset_stores()


def test_collection_name_is_namespaced_per_course():
    assert collection_name(310) == "course_310"
    assert collection_name(1) != collection_name(2)


def test_get_embeddings_is_cached():
    # The embedding model is expensive to construct, so it must be built once.
    assert get_embeddings() is get_embeddings()


@patch("src.store.Chroma")
def test_get_vector_store_requests_cosine_space(mock_chroma):
    """Chroma defaults to squared L2, which makes LangChain emit negative
    relevance scores via 1 - distance / sqrt(2). Cosine is required for both
    correct ranking and displayable scores."""
    get_vector_store(99001)

    kwargs = mock_chroma.call_args.kwargs
    assert kwargs["collection_metadata"] == {"hnsw:space": "cosine"}
    assert kwargs["collection_name"] == "course_99001"


@patch("src.store.Chroma")
def test_get_vector_store_shares_the_cached_embeddings(mock_chroma):
    get_vector_store(1)
    get_vector_store(2)

    first = mock_chroma.call_args_list[0].kwargs["embedding_function"]
    second = mock_chroma.call_args_list[1].kwargs["embedding_function"]
    assert first is second


@patch("src.store.Chroma")
def test_get_vector_store_is_cached_per_course(mock_chroma):
    """Two clients over one persist directory do not reliably see each other's
    writes, so the same course must always get the same instance."""
    first = get_vector_store(42)
    again = get_vector_store(42)
    get_vector_store(43)

    assert first is again
    # A patched Chroma returns one shared mock whatever the arguments, so the
    # construction count is what shows each course was built exactly once.
    assert mock_chroma.call_count == 2
    assert [c.kwargs["collection_name"] for c in mock_chroma.call_args_list] == [
        "course_42",
        "course_43",
    ]


@patch("src.store.Chroma")
def test_reset_stores_drops_cached_collections(mock_chroma):
    get_vector_store(7)
    reset_stores()
    get_vector_store(7)

    # Without the reset the second call would have been served from cache.
    assert mock_chroma.call_count == 2
