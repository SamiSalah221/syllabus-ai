import json
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from src.api import app
from src.extraction import CourseSummary
from tests.test_calendar_and_pdf import one_page_pdf

client = TestClient(app)


def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


@patch("src.api.get_user_courses")
def test_list_courses(mock_get_courses):
    from src.canvas_client import CourseInfo

    mock_get_courses.return_value = [
        CourseInfo(id=1, name="Intro to CS", code="CS101"),
        CourseInfo(id=2, name="Data Structures", code="CS201"),
    ]

    response = client.get("/courses")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 2
    assert data[0]["name"] == "Intro to CS"


@patch("src.api.get_user_courses")
def test_list_courses_canvas_not_configured(mock_get_courses):
    mock_get_courses.side_effect = ValueError("CANVAS_API_URL must be set")

    response = client.get("/courses")
    assert response.status_code == 503


@patch("src.api.has_course_data")
@patch("src.api.generate_answer")
def test_chat_success(mock_generate, mock_has_data):
    mock_has_data.return_value = True

    mock_result = MagicMock()
    mock_result.answer = "The midterm is on March 15th."
    mock_source = MagicMock()
    mock_source.content = "Midterm exam: March 15, 2026"
    mock_source.source_type = "syllabus"
    mock_source.score = 0.92
    mock_result.sources = [mock_source]

    mock_generate.return_value = mock_result

    response = client.post(
        "/chat",
        json={"question": "When is the midterm?", "course_id": 1},
    )
    assert response.status_code == 200
    data = response.json()
    assert "midterm" in data["answer"].lower()
    assert len(data["sources"]) == 1


@patch("src.api.has_course_data")
def test_chat_no_data(mock_has_data):
    mock_has_data.return_value = False

    response = client.post(
        "/chat",
        json={"question": "When is the midterm?", "course_id": 999},
    )
    assert response.status_code == 404


def _summary_payload(**overrides):
    payload = {
        "course_id": 1,
        "course_name": "CSE 310",
        "key_dates": [{"title": "Midterm Exam", "date": "2026-03-11", "kind": "exam"}],
        "grading": [{"name": "Midterm Exam", "weight_percent": 25}],
        "late_policy": "Ten percent per day.",
    }
    payload.update(overrides)
    return CourseSummary(**payload)


@patch("src.api.ingest_from_text")
def test_ingest_pdf_extracts_and_ingests(mock_ingest):
    mock_ingest.return_value = 3

    response = client.post(
        "/ingest/pdf",
        data={"course_id": 1, "course_name": "CSE 310"},
        files={
            "files": (
                "syllabus.pdf",
                one_page_pdf("Midterm Exam: March 11, 2026"),
                "application/pdf",
            )
        },
    )

    assert response.status_code == 200
    assert response.json()["chunks_created"] == 3
    # The extracted text, not the raw bytes, is what gets ingested.
    assert "Midterm Exam" in mock_ingest.call_args.args[2]


@patch("src.api.ingest_from_text")
def test_ingest_pdf_reads_several_files_and_keeps_the_page_text(mock_ingest):
    """A course attaches the syllabus, the schedule, and the rubric separately,
    and the page usually says something none of them do."""
    mock_ingest.return_value = 5

    response = client.post(
        "/ingest/pdf",
        data={
            "course_id": 1,
            "course_name": "CSE 310",
            "extra_text": "Announcement: the midterm moved to March 18.",
        },
        files=[
            (
                "files",
                ("syllabus.pdf", one_page_pdf("Grading: exams 60 percent"), "application/pdf"),
            ),
            (
                "files",
                ("rubric.pdf", one_page_pdf("Late work loses ten percent"), "application/pdf"),
            ),
        ],
    )

    assert response.status_code == 200
    assert response.json()["files_read"] == 2

    ingested = mock_ingest.call_args.args[2]
    assert "exams 60 percent" in ingested
    assert "Late work loses ten percent" in ingested
    assert "midterm moved to March 18" in ingested


@patch("src.api.ingest_from_text")
def test_one_unreadable_attachment_does_not_lose_the_others(mock_ingest):
    mock_ingest.return_value = 2

    response = client.post(
        "/ingest/pdf",
        data={"course_id": 1, "course_name": "CSE 310"},
        files=[
            ("files", ("good.pdf", one_page_pdf("Final exam: May 6"), "application/pdf")),
            ("files", ("broken.pdf", b"not a pdf at all", "application/pdf")),
        ],
    )

    assert response.status_code == 200
    assert response.json()["files_read"] == 1
    assert len(response.json()["files_failed"]) == 1
    assert "Final exam" in mock_ingest.call_args.args[2]


def test_ingest_pdf_rejects_a_file_that_is_not_a_pdf():
    response = client.post(
        "/ingest/pdf",
        data={"course_id": 1, "course_name": "CSE 310"},
        files={"files": ("notes.txt", b"just some text", "application/pdf")},
    )

    assert response.status_code == 400
    # This message describes the user's own file, so it is safe to show.
    assert "not a PDF or a Word document" in response.json()["detail"]


@patch("src.api.load_summary")
def test_course_summary_returns_the_stored_facts(mock_load):
    mock_load.return_value = _summary_payload()

    response = client.get("/courses/1/summary")

    assert response.status_code == 200
    data = response.json()
    assert data["key_dates"][0]["date"] == "2026-03-11"
    assert data["grading"][0]["weight_percent"] == 25


@patch("src.api.load_summary")
def test_course_summary_404_when_not_ingested(mock_load):
    mock_load.return_value = None

    assert client.get("/courses/999/summary").status_code == 404


@patch("src.api.load_summary")
def test_deadlines_ics_downloads_a_calendar(mock_load):
    mock_load.return_value = _summary_payload()

    response = client.get("/courses/1/deadlines.ics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/calendar")
    assert "attachment" in response.headers["content-disposition"]
    assert response.text.startswith("BEGIN:VCALENDAR")
    assert "DTSTART;VALUE=DATE:20260311" in response.text


@patch("src.api.load_summary")
def test_deadlines_ics_404_when_no_dates_were_found(mock_load):
    mock_load.return_value = _summary_payload(key_dates=[])

    response = client.get("/courses/1/deadlines.ics")
    assert response.status_code == 404
    assert "No dates" in response.json()["detail"]


def _parse_sse(text):
    """Return the decoded event payloads from an SSE response body."""
    events = []
    for line in text.splitlines():
        if not line.startswith("data: "):
            continue
        payload = line[len("data: ") :]
        events.append("[DONE]" if payload == "[DONE]" else json.loads(payload))
    return events


@patch("src.api.has_course_data")
@patch("src.api.generate_answer_stream")
def test_chat_stream_emits_sources_then_tokens_then_done(mock_stream, mock_has_data):
    mock_has_data.return_value = True

    source = MagicMock()
    source.content = "Final exam: May 4, 2026"
    source.source_type = "syllabus"
    source.score = 0.8123
    mock_stream.return_value = ([source], iter(["The final ", "is May 4."]))

    response = client.post(
        "/chat/stream",
        json={"question": "When is the final?", "course_id": 1},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events = _parse_sse(response.text)

    assert events[0]["type"] == "sources"
    assert events[0]["sources"][0]["source_type"] == "syllabus"
    assert events[0]["sources"][0]["score"] == 0.812  # rounded for display
    assert [e["content"] for e in events[1:-1]] == ["The final ", "is May 4."]
    assert events[-1] == "[DONE]"


@patch("src.api.has_course_data")
def test_chat_stream_404_without_course_data(mock_has_data):
    mock_has_data.return_value = False

    response = client.post(
        "/chat/stream",
        json={"question": "When is the final?", "course_id": 999},
    )
    assert response.status_code == 404


@patch("src.api.has_course_data")
@patch("src.api.generate_answer_stream")
def test_chat_stream_reports_mid_stream_failure_as_event(mock_stream, mock_has_data):
    mock_has_data.return_value = True

    def exploding():
        yield "partial"
        raise RuntimeError("provider died")

    mock_stream.return_value = ([], exploding())

    response = client.post(
        "/chat/stream",
        json={"question": "When is the final?", "course_id": 1},
    )

    # Headers are already sent, so the failure arrives as an error event.
    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert any(e != "[DONE]" and e.get("type") == "error" for e in events)
    assert events[-1] == "[DONE]"


def test_get_conversation_reuses_state_per_session_and_course():
    from src.api import _get_conversation, conversations

    conversations.clear()

    first = _get_conversation("local", "session-a", 1)
    again = _get_conversation("local", "session-a", 1)
    other_course = _get_conversation("local", "session-a", 2)
    other_session = _get_conversation("local", "session-b", 1)
    other_tenant = _get_conversation("abc123", "session-a", 1)

    assert first is again
    assert first is not other_course
    assert first is not other_session
    assert first is not other_tenant
    assert len(conversations) == 4

    conversations.clear()


def test_get_conversation_evicts_oldest_past_the_cap():
    from src.api import MAX_CONVERSATIONS, _get_conversation, conversations

    conversations.clear()

    for i in range(MAX_CONVERSATIONS):
        _get_conversation("local", f"session-{i}", 1)

    # Touch the oldest so it is no longer the eviction candidate.
    _get_conversation("local", "session-0", 1)
    _get_conversation("local", "overflow-session", 1)

    assert len(conversations) == MAX_CONVERSATIONS
    assert "local:session-0:1" in conversations
    assert "local:overflow-session:1" in conversations
    assert "local:session-1:1" not in conversations

    conversations.clear()


@patch("src.api.ingest_from_text")
def test_ingest_text(mock_ingest):
    mock_ingest.return_value = 5

    response = client.post(
        "/ingest/text",
        json={
            "course_id": 99999,
            "course_name": "Test Course",
            "syllabus_text": "This is a test syllabus.",
        },
    )
    assert response.status_code == 200
    assert response.json()["chunks_created"] == 5


def test_ready_is_unchecked_when_no_cloud_provider_is_configured():
    """Locally the provider is a laptop, and a probe that loads a model is worse."""
    import src.readiness

    src.readiness.reset()
    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "unchecked"


def test_ready_reports_the_model_that_answered():
    import src.readiness

    src.readiness.reset()
    provider = MagicMock(model="openai/gpt-oss-120b")
    provider.chat.return_value = "OK"

    with patch("src.readiness._probe_applies", return_value=True):
        with patch("src.readiness.get_provider", return_value=provider):
            response = client.get("/ready")

    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "ready"
    assert body["model"] == "openai/gpt-oss-120b"
    src.readiness.reset()


def test_ready_is_503_when_the_model_will_not_answer():
    """The five day outage looked healthy. This is the check that would not have."""
    import src.readiness

    src.readiness.reset()
    provider = MagicMock(model="llama-3.3-70b-versatile")
    provider.chat.side_effect = RuntimeError("model_not_found")

    with patch("src.readiness._probe_applies", return_value=True):
        with patch("src.readiness.get_provider", return_value=provider):
            response = client.get("/ready")

    body = response.json()
    assert response.status_code == 503
    assert body["status"] == "degraded"
    assert "model_not_found" in body["error"]
    src.readiness.reset()


def test_ready_does_not_ask_the_provider_again_inside_the_cache_window():
    """Otherwise anyone outside could spend the daily budget two tokens at a time."""
    import src.readiness

    src.readiness.reset()
    provider = MagicMock(model="openai/gpt-oss-120b")
    provider.chat.return_value = "OK"

    with patch("src.readiness._probe_applies", return_value=True):
        with patch("src.readiness.get_provider", return_value=provider):
            client.get("/ready")
            client.get("/ready")
            client.get("/ready")

    assert provider.chat.call_count == 1
    src.readiness.reset()


def test_a_stale_readiness_answer_is_re_checked_after_the_window():
    import src.readiness

    src.readiness.reset()
    provider = MagicMock(model="openai/gpt-oss-120b")
    provider.chat.return_value = "OK"

    with patch("src.readiness._probe_applies", return_value=True):
        with patch("src.readiness.get_provider", return_value=provider):
            src.readiness.readiness()
            with patch("src.readiness.READY_TTL_SECONDS", 0):
                src.readiness.readiness()

    assert provider.chat.call_count == 2
    src.readiness.reset()


def test_health_stays_free_of_the_provider():
    """The extension wakes the server with this on every first open."""
    provider = MagicMock()

    with patch("src.readiness.get_provider", return_value=provider):
        assert client.get("/health").status_code == 200

    provider.chat.assert_not_called()


def test_a_word_syllabus_is_read_like_any_other_file():
    """A real course attaches a .docx, and it used to be dropped in silence."""
    from tests.test_documents import docx, paragraph, table

    data = docx(
        paragraph("CSE 330 Operating Systems")
        + table([["Component", "Weight"], ["Projects", "40 percent"]])
    )

    with patch("src.api.ingest_from_text", return_value=4) as ingest:
        with patch("src.api.load_summary", return_value=None):
            response = client.post(
                "/ingest/files",
                data={"course_id": 330, "course_name": "CSE 330"},
                files={"files": ("syllabus.docx", data, "application/octet-stream")},
            )

    assert response.status_code == 200
    assert response.json()["files_read"] == 1
    text = ingest.call_args.args[2]
    assert "CSE 330 Operating Systems" in text
    assert "Projects\t40 percent" in text


def test_the_old_pdf_route_still_answers():
    """An extension that has not updated yet is still asking for /ingest/pdf."""
    with patch("src.api.ingest_from_text", return_value=1):
        with patch("src.api.load_summary", return_value=None):
            response = client.post(
                "/ingest/pdf",
                data={"course_id": 1, "course_name": "CSE 310"},
                files={
                    "files": ("syllabus.pdf", one_page_pdf("Midterm"), "application/pdf")
                },
            )

    assert response.status_code == 200


def test_canvas_due_dates_survive_a_file_ingest():
    """The worker dropped these for every file course, losing every real date."""
    import json as json_module

    rows = [{"title": "Homework 1", "due_at": "2026-03-11T23:59:00Z"}]

    with patch("src.api.ingest_from_text", return_value=2) as ingest:
        with patch("src.api.load_summary", return_value=None):
            response = client.post(
                "/ingest/files",
                data={
                    "course_id": 1,
                    "course_name": "CSE 310",
                    "assignments": json_module.dumps(rows),
                },
                files={"files": ("s.pdf", one_page_pdf("Anything"), "application/pdf")},
            )

    assert response.status_code == 200
    assert ingest.call_args.kwargs["assignments"] == rows


def test_unparseable_assignments_do_not_lose_the_whole_ingestion():
    with patch("src.api.ingest_from_text", return_value=2) as ingest:
        with patch("src.api.load_summary", return_value=None):
            response = client.post(
                "/ingest/files",
                data={"course_id": 1, "course_name": "CSE 310", "assignments": "{not json"},
                files={"files": ("s.pdf", one_page_pdf("Anything"), "application/pdf")},
            )

    assert response.status_code == 200
    assert ingest.call_args.kwargs["assignments"] == []


def test_a_file_ingest_says_when_the_facts_could_not_be_pulled_out():
    """The Facts tab used to say to open the chat tab so the syllabus gets read."""
    with patch("src.api.ingest_from_text", return_value=3):
        with patch("src.api.load_summary", return_value=None):
            response = client.post(
                "/ingest/files",
                data={"course_id": 1, "course_name": "CSE 310"},
                files={"files": ("s.pdf", one_page_pdf("Anything"), "application/pdf")},
            )

    assert response.json()["extraction"] == "failed"


def test_a_text_ingest_says_when_the_facts_could_not_be_pulled_out():
    with patch("src.api.ingest_from_text", return_value=3):
        with patch("src.api.load_summary", return_value=None):
            response = client.post(
                "/ingest/text",
                json={
                    "course_id": 1,
                    "course_name": "CSE 310",
                    "syllabus_text": "A syllabus with nothing a model can pull out.",
                },
            )

    assert response.json()["extraction"] == "failed"
