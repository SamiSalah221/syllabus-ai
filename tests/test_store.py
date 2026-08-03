from unittest.mock import patch

from src.store import collection_name, get_embeddings, get_vector_store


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
