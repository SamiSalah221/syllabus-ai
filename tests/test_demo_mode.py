"""Demo mode is what a public deployment runs, so its guards are worth testing.

The endpoints are re-imported with DEMO_MODE patched, because the flag is read at
import time by design: a deployment sets it once and never changes it at runtime.
"""

import json
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.api import app
from src.demo import DEMO_COURSE_BASE, DEMO_COURSES, demo_courses

client = TestClient(app)


def test_demo_courses_are_stable_and_named():
    courses = demo_courses()

    assert len(courses) == len(DEMO_COURSES)
    # Ids must not move between restarts, or a bookmarked course changes meaning.
    assert courses[0]["id"] == DEMO_COURSE_BASE
    assert all(c["name"] and not c["name"].endswith(".txt") for c in courses)


def test_demo_course_ids_are_unique():
    ids = [c["id"] for c in demo_courses()]
    assert len(ids) == len(set(ids))


@patch("src.api.DEMO_MODE", True)
def test_courses_endpoint_serves_the_bundled_set_in_demo_mode():
    response = client.get("/courses")

    assert response.status_code == 200
    data = response.json()
    assert len(data) == len(DEMO_COURSES)
    assert data[0]["id"] >= DEMO_COURSE_BASE


@patch("src.api.DEMO_MODE", True)
def test_text_ingestion_is_closed_in_demo_mode():
    response = client.post(
        "/ingest/text",
        json={"course_id": 1, "course_name": "X", "syllabus_text": "anything"},
    )

    assert response.status_code == 403
    assert "read only demo" in response.json()["detail"]


@patch("src.api.DEMO_MODE", True)
def test_canvas_ingestion_is_closed_in_demo_mode():
    assert client.post("/ingest/1").status_code == 403


@patch("src.api.DEMO_MODE", True)
def test_pdf_upload_is_closed_in_demo_mode():
    response = client.post(
        "/ingest/pdf",
        data={"course_id": 1, "course_name": "X"},
        files={"files": ("s.pdf", b"%PDF-1.4", "application/pdf")},
    )

    # Rejected before the file is even parsed.
    assert response.status_code == 403


@patch("src.api.DEMO_MODE", False)
def test_ingestion_is_open_when_not_in_demo_mode():
    with patch("src.api.ingest_from_text", return_value=2) as mock_ingest:
        response = client.post(
            "/ingest/text",
            json={"course_id": 1, "course_name": "X", "syllabus_text": "anything"},
        )

    assert response.status_code == 200
    mock_ingest.assert_called_once()


@patch("src.demo.ingest_from_text")
@patch("src.demo.load_summary", return_value=None)
@patch("src.demo.has_course_data", return_value=False)
def test_preload_indexes_every_bundled_syllabus(mock_has, mock_summary, mock_ingest):
    from src.demo import preload

    assert preload() == len(DEMO_COURSES)
    assert mock_ingest.call_count == len(DEMO_COURSES)

    # Real text is ingested, under the course's display name.
    course_id, name, text = mock_ingest.call_args.args
    assert course_id >= DEMO_COURSE_BASE
    assert not name.endswith(".txt")
    assert len(text) > 500


@patch("src.store.reopen_chroma")
@patch("src.demo.ingest_from_text")
@patch("src.demo.load_summary", return_value=None)
@patch("src.demo.has_course_data", return_value=False)
def test_preload_reopens_chroma_before_anyone_reads(
    mock_has, mock_summary, mock_ingest, mock_reopen
):
    """Chroma cannot reliably read a collection the same process just wrote.

    Preload writes five and the same process then answers questions about them.
    Measured without this call: two of six cold starts left a course returning a
    500 for the life of the container, and a visitor picking that course saw a
    broken demo.
    """
    from src.demo import preload

    preload()

    mock_reopen.assert_called_once()


@patch("src.store.reopen_chroma")
@patch("src.demo.ingest_from_text")
@patch("src.demo.has_course_data", return_value=True)
def test_preload_does_not_reopen_chroma_when_it_wrote_nothing(
    mock_has, mock_ingest, mock_reopen
):
    from src.demo import preload

    preload()

    mock_reopen.assert_not_called()


@patch("src.demo.ingest_from_text")
@patch("src.demo.has_course_data", return_value=True)
def test_preload_is_a_no_op_on_a_warm_restart(mock_has, mock_ingest):
    """Spaces restart often. Reindexing every time would make each one slow."""
    from src.demo import preload

    assert preload() == 0
    mock_ingest.assert_not_called()


@patch("src.demo.ingest_from_text")
@patch("src.demo.load_summary", return_value=object())
@patch("src.demo.has_course_data", return_value=False)
def test_preload_skips_summarizing_when_one_already_exists(mock_has, mock_summary, mock_ingest):
    from src.demo import preload

    preload()

    # An LLM call per syllabus on every cold start would be wasteful.
    assert mock_ingest.call_args.kwargs["summarize"] is False


def test_every_demo_course_ships_with_a_baked_summary():
    """A hosted demo scales to zero, so its filesystem is rebuilt on every cold
    start. Without these files each one would cost five LLM calls."""
    from src.demo import BAKED_SUMMARIES

    for course in demo_courses():
        assert (BAKED_SUMMARIES / f"course_{course['id']}.json").exists(), course["name"]


def test_baked_summaries_are_valid_and_complete():
    from src.demo import BAKED_SUMMARIES
    from src.extraction import CourseSummary

    for course in demo_courses():
        raw = (BAKED_SUMMARIES / f"course_{course['id']}.json").read_text(encoding="utf-8")
        summary = CourseSummary(**json.loads(raw))

        assert summary.grading, f"{course['name']} has no grading breakdown"
        # A syllabus whose weights do not sum to 100 means extraction missed one.
        assert abs(summary.grading_total - 100) < 0.5, (
            f"{course['name']} grading totals {summary.grading_total}"
        )


@patch("src.demo.ingest_from_text")
@patch("src.demo.has_course_data", return_value=False)
def test_preload_uses_the_baked_summary_instead_of_calling_a_model(mock_has, mock_ingest, tmp_path):
    from src import extraction
    from src.demo import preload

    with patch.object(extraction, "SUMMARY_DIR", tmp_path), patch(
        "src.demo.SUMMARY_DIR", tmp_path
    ):
        preload()

    # Every course had a summary restored, so none needed extracting.
    assert all(call.kwargs["summarize"] is False for call in mock_ingest.call_args_list)


def test_restore_baked_summary_reports_a_missing_one(tmp_path):
    from src.demo import restore_baked_summary

    with patch("src.demo.BAKED_SUMMARIES", tmp_path):
        assert restore_baked_summary(800000) is False


def test_preload_runs_at_startup_only_in_demo_mode():
    from src.api import preload_demo_courses

    with patch("src.api.DEMO_MODE", False), patch("src.demo.preload") as mock_preload:
        preload_demo_courses()
        mock_preload.assert_not_called()


def test_preload_failure_does_not_stop_the_server():
    from src.api import preload_demo_courses

    with patch("src.api.DEMO_MODE", True), patch(
        "src.demo.preload", side_effect=RuntimeError("no disk")
    ):
        # A crash here would put a Space into a restart loop.
        preload_demo_courses()


def test_root_serves_the_demo_page_when_present():
    response = client.get("/")

    assert response.status_code == 200
    # Either the page, or the json fallback when static/ is absent.
    if "text/html" in response.headers["content-type"]:
        assert "SyllabusAI" in response.text
    else:
        assert response.json()["service"] == "SyllabusAI"
