"""A rate limited provider is a wait, never a 500."""

from unittest.mock import MagicMock, patch

import pytest

from src.llm import ProviderBusy, ProviderDailyLimit
from tests.test_hosted import (
    INSTALL_A,
    SYLLABUS_A,
    headers,
    hosted,  # noqa: F401 - the fixture
)
from tests.test_multi_course import add, events, ref, spent

ONE = {"question": "When is the midterm?", "course_id": 1}
MANY = {"question": "When is the midterm?", "courses": [ref(1)]}


def _provider(error):
    def dead(*args, **kwargs):
        raise error
        yield

    provider = MagicMock()
    provider.chat.side_effect = error
    provider.stream.side_effect = dead
    return provider


@pytest.mark.parametrize("route, body", [("/chat", ONE), ("/chat/courses", MANY)])
def test_all_models_limited_is_503_busy_and_refunded(hosted, route, body):  # noqa: F811
    add(hosted, INSTALL_A, 1, SYLLABUS_A)
    before = spent()

    with patch("src.generation.get_provider", return_value=_provider(ProviderBusy(17))):
        response = hosted.post(route, json=body, headers=headers(INSTALL_A))

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "17"
    assert response.json()["detail"] == {
        "code": "busy",
        "detail": "SyllabusAI is answering a lot of questions right now.",
        "retry_after": 17,
    }
    assert spent() == before


@pytest.mark.parametrize(
    "route, body", [("/chat/stream", ONE), ("/chat/courses/stream", MANY)]
)
def test_a_limited_stream_says_busy_in_an_event(hosted, route, body):  # noqa: F811
    add(hosted, INSTALL_A, 1, SYLLABUS_A)
    before = spent()

    with patch("src.generation.get_provider", return_value=_provider(ProviderBusy(17))):
        response = hosted.post(route, json=body, headers=headers(INSTALL_A))

    error = events(response)[1]
    assert error["type"] == "error"
    assert error["code"] == "busy"
    assert error["retry_after"] == 17
    assert error["message"] == error["detail"]
    assert events(response)[-1] == "[DONE]"
    assert spent() == before


@pytest.mark.parametrize("route, body", [("/chat", ONE), ("/chat/courses", MANY)])
def test_a_daily_limit_is_the_budget_refusal(hosted, route, body):  # noqa: F811
    add(hosted, INSTALL_A, 1, SYLLABUS_A)

    provider = _provider(ProviderDailyLimit(3600))
    with patch("src.generation.get_provider", return_value=provider):
        response = hosted.post(route, json=body, headers=headers(INSTALL_A))
        streamed = hosted.post(f"{route}/stream", json=body, headers=headers(INSTALL_A))

    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "global_budget"
    assert response.json()["detail"]["retry_at"]
    assert events(streamed)[1]["code"] == "global_budget"


@pytest.mark.parametrize(
    "error, outcome, wait",
    [
        (ProviderBusy(17), "deferred_busy", 17),
        (ProviderDailyLimit(3600), "deferred_global_budget", None),
    ],
)
def test_extraction_under_the_limit_is_deferred_not_failed(
    hosted, error, outcome, wait  # noqa: F811
):
    before = spent()
    with patch("src.extraction.get_provider", return_value=_provider(error)):
        text = hosted.post(
            "/ingest/text",
            json={"course_id": 1, "course_name": "A", "syllabus_text": SYLLABUS_A},
            headers=headers(INSTALL_A),
        )
        files = hosted.post(
            "/ingest/files",
            data={"course_id": 2, "course_name": "A", "extra_text": SYLLABUS_A},
            files=[("files", ("a.pdf", b"nonsense", "application/pdf"))],
            headers=headers(INSTALL_A),
        )

    for response in (text, files):
        assert response.status_code == 200
        assert response.json()["extraction"] == outcome
        assert response.json().get("retry_after") == wait
        assert response.json()["chunks_created"] > 0
    assert spent() == before


def test_the_demo_preload_and_local_ingest_survive_a_busy_provider(tmp_path, monkeypatch):
    import src.extraction
    import src.ingestion
    import src.store

    monkeypatch.setattr(src.store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(src.extraction, "SUMMARY_DIR", tmp_path / "summaries")
    src.store.reset_stores()

    with patch("src.extraction.get_provider", return_value=_provider(ProviderBusy(5))):
        assert src.ingestion.ingest_from_text(1, "A", SYLLABUS_A) > 0
        with patch("src.ingestion.get_syllabus") as canvas:
            canvas.return_value.course_id = 2
            canvas.return_value.course_name = "A"
            canvas.return_value.syllabus_text = SYLLABUS_A
            canvas.return_value.assignments = []
            assert src.ingestion.ingest_course(2) > 0

    src.store.reset_stores()


def test_a_reader_that_cannot_see_a_write_reopens_chroma_once():
    from src import retrieval

    calls = []

    def read(store):
        calls.append(store)
        if len(calls) == 1:
            raise RuntimeError("Error creating hnsw segment reader: Nothing found on disk")
        return "found"

    with patch.object(retrieval, "get_vector_store"), patch.object(
        retrieval, "reopen_chroma"
    ) as reopen:
        assert retrieval._read_store(1, "local", read) == "found"
        reopen.assert_called_once()

        with pytest.raises(ValueError):
            retrieval._read_store(1, "local", MagicMock(side_effect=ValueError("other")))
        reopen.assert_called_once()


def test_a_long_timetable_stays_within_the_prompt_cap():
    from src.budget import estimate_message_tokens
    from src.generation import ConversationState, _build_messages
    from src.retrieval import CourseScope, RetrievedChunk

    courses = [CourseScope(i, f"Course number {i}", "local") for i in range(15)]
    filler = "Attendance is expected at every meeting of this class. " * 17
    chunks = [
        RetrievedChunk(
            content=f"{filler}\nThe midterm is on March {i + 1}.",
            source_type="syllabus",
            score=0.5,
            metadata={"course_id": i, "course_name": f"Course number {i}"},
        )
        for i in range(15)
    ]
    conversation = ConversationState(course_id=None)
    for _ in range(5):
        conversation.add_message("user", "q" * 400)
        conversation.add_message("assistant", "a" * 600)

    messages = _build_messages("When is the midterm?", chunks, conversation, courses)

    assert estimate_message_tokens(messages) <= 2500
    # The line that answers sits at the end of every passage and must survive.
    for i in range(15):
        assert f"March {i + 1}." in messages[-1]["content"]
    # Only the latest exchange fitted.
    assert len(messages) == 4
    assert len(chunks[0].content) > 900
