from unittest.mock import MagicMock, patch

from langchain_core.documents import Document

from src.ranking import rerank


def _docs(*texts):
    return [Document(page_content=t, metadata={}) for t in texts]


@patch("src.ranking.get_reranker")
def test_rerank_orders_by_model_score_not_input_order(mock_get_reranker):
    model = MagicMock()
    # The second document is the relevant one, which is the case dense search
    # gets wrong and this stage exists to correct.
    model.predict.return_value = [-2.0, 3.0]
    mock_get_reranker.return_value = model

    documents = _docs("Course description", "Midterm: March 11")
    ranked = rerank("When is the midterm?", documents, k=2)

    assert [d.page_content for d, _ in ranked] == ["Midterm: March 11", "Course description"]


@patch("src.ranking.get_reranker")
def test_rerank_scores_are_squashed_into_zero_to_one(mock_get_reranker):
    model = MagicMock()
    model.predict.return_value = [3.0, 0.0, -3.0]
    mock_get_reranker.return_value = model

    ranked = rerank("q", _docs("a", "b", "c"), k=3)
    scores = [score for _, score in ranked]

    assert all(0.0 < s < 1.0 for s in scores)
    assert scores == sorted(scores, reverse=True)
    # A logit of zero is an even chance.
    assert abs(scores[1] - 0.5) < 1e-6


@patch("src.ranking.get_reranker")
def test_rerank_truncates_to_k(mock_get_reranker):
    model = MagicMock()
    model.predict.return_value = [1.0, 2.0, 3.0, 4.0]
    mock_get_reranker.return_value = model

    assert len(rerank("q", _docs("a", "b", "c", "d"), k=2)) == 2


@patch("src.ranking.get_reranker")
def test_rerank_pairs_every_document_with_the_question(mock_get_reranker):
    model = MagicMock()
    model.predict.return_value = [1.0, 2.0]
    mock_get_reranker.return_value = model

    rerank("When is the final?", _docs("a", "b"), k=2)

    assert model.predict.call_args.args[0] == [
        ("When is the final?", "a"),
        ("When is the final?", "b"),
    ]


def test_rerank_of_nothing_does_not_load_the_model():
    with patch("src.ranking.get_reranker") as mock_get_reranker:
        assert rerank("q", [], k=5) == []
        mock_get_reranker.assert_not_called()
