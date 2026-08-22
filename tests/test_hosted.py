"""End to end behaviour of a hosted, multi tenant deployment.

These exercise the API surface with real ingestion and retrieval against a
temporary data directory. The LLM is the only thing mocked, because what is
under test is who can see whose syllabus, and whether re-ingesting a course the
server has forgotten costs a model call.
"""

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

INSTALL_A = "9f8a1c2d-3e4b-4f56-9a7b-8c9d0e1f2a3b"
INSTALL_B = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"

SYLLABUS_A = """CSE 340 Principles of Programming Languages.
The midterm exam is on March 11, 2026 and is worth 25 percent of your grade.
Late work loses ten percent per day.
"""

SYLLABUS_B = """BIO 201 Human Anatomy.
The midterm exam is on April 2, 2026 and is worth 40 percent of your grade.
Lab attendance is mandatory.
"""


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    """A server in hosted mode, writing to a throwaway data directory.

    Configuration is patched attribute by attribute rather than reloading the
    modules. Reloading rebinds every class in them, so an exception raised
    afterwards is a different object than the one another test module imported,
    and `pytest.raises` stops matching it.
    """
    import src.api
    import src.budget
    import src.extraction
    import src.store
    import src.tenancy

    monkeypatch.setattr(src.tenancy, "HOSTED_MODE", True)
    monkeypatch.setattr(src.api, "HOSTED_MODE", True)
    monkeypatch.setattr(src.api, "DEMO_MODE", False)
    monkeypatch.setattr(src.store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(src.extraction, "SUMMARY_DIR", tmp_path / "summaries")

    # Tests tighten these to reach the refusal paths without burning a real
    # budget, so they are restored rather than left for whatever runs next.
    monkeypatch.setattr(src.budget.budget, "global_tokens", 10_000_000)
    monkeypatch.setattr(src.budget.budget, "install_chats", 1000)
    monkeypatch.setattr(src.budget.budget, "install_ingests", 1000)

    # The budget clears itself when the UTC date changes. A run that straddles
    # midnight would reset counters between two requests of the same test and
    # turn an expected refusal into a success, which is a genuinely rare failure
    # and an extremely confusing one. Pinning the day removes it.
    monkeypatch.setattr(src.budget, "_today", lambda: "2026-08-05")

    src.store.reset_stores()
    src.tenancy.registry.clear()
    src.budget.budget.reset()

    with TestClient(src.api.app) as client:
        yield client

    # The next test gets its own tmp_path, so nothing may keep pointing here.
    src.store.reset_stores()
    src.tenancy.registry.clear()
    src.budget.budget.reset()


def save_a_summary(course_id, course_name, syllabus_text, tenant="local"):
    """Stand in for extraction: writes a real summary without a model call."""
    from src.extraction import CourseSummary, save_summary

    summary = CourseSummary(course_id=course_id, course_name=course_name)
    save_summary(summary, tenant)
    return summary


def headers(install_id, host="canvas.asu.edu"):
    return {"X-Install-Id": install_id, "X-Canvas-Host": host}


def ingest(client, install_id, course_id, text, **body):
    return client.post(
        "/ingest/text",
        json={
            "course_id": course_id,
            "course_name": "A Course",
            "syllabus_text": text,
            **body,
        },
        headers=headers(install_id),
    )


def test_two_installs_do_not_see_each_others_courses(hosted):
    """The same course id at two schools is two different courses."""
    with patch("src.ingestion._summarize", return_value=None):
        assert ingest(hosted, INSTALL_A, 12345, SYLLABUS_A).status_code == 200
        assert ingest(hosted, INSTALL_B, 12345, SYLLABUS_B).status_code == 200

    def answer_from(install_id):
        with patch("src.generation.get_provider") as provider:
            provider.return_value.chat.return_value = "ok"
            response = hosted.post(
                "/chat",
                json={"question": "When is the midterm?", "course_id": 12345},
                headers=headers(install_id),
            )
        assert response.status_code == 200
        return " ".join(s["content"] for s in response.json()["sources"])

    assert "March 11" in answer_from(INSTALL_A)
    assert "April 2" not in answer_from(INSTALL_A)
    assert "April 2" in answer_from(INSTALL_B)


def test_summaries_are_separated_per_install(hosted):
    from src.extraction import CourseSummary, GradeComponent

    def summary_for(name):
        return CourseSummary(
            course_id=12345,
            course_name=name,
            grading=[GradeComponent(name="Midterm", weight_percent=25)],
        ).model_dump(mode="json")

    with patch("src.ingestion._summarize", return_value=None):
        ingest(hosted, INSTALL_A, 12345, SYLLABUS_A, summary=summary_for("Course A"))
        ingest(hosted, INSTALL_B, 12345, SYLLABUS_B, summary=summary_for("Course B"))

    a = hosted.get("/courses/12345/summary", headers=headers(INSTALL_A))
    b = hosted.get("/courses/12345/summary", headers=headers(INSTALL_B))

    assert a.json()["course_name"] == "Course A"
    assert b.json()["course_name"] == "Course B"


def test_a_supplied_summary_is_stored_without_calling_the_model(hosted):
    """This is what makes re-ingest free after the server scales to zero."""
    from src.extraction import CourseSummary, KeyDate

    summary = CourseSummary(
        course_id=777,
        course_name="Cached Course",
        key_dates=[KeyDate(title="Midterm", date="2026-03-11", kind="exam")],
    ).model_dump(mode="json")

    with patch("src.extraction.get_provider") as provider:
        response = ingest(hosted, INSTALL_A, 777, SYLLABUS_A, summary=summary)
        provider.assert_not_called()

    assert response.status_code == 200
    assert response.json()["summary"]["key_dates"][0]["title"] == "Midterm"

    stored = hosted.get("/courses/777/summary", headers=headers(INSTALL_A))
    assert stored.json()["course_name"] == "Cached Course"


def test_ingest_returns_the_summary_so_the_client_can_cache_it(hosted):
    from src.extraction import CourseSummary, GradeComponent

    extracted = CourseSummary(
        course_id=888,
        course_name="A Course",
        grading=[GradeComponent(name="Final", weight_percent=40)],
    )

    with patch("src.extraction.extract_summary", return_value=extracted):
        response = ingest(hosted, INSTALL_A, 888, SYLLABUS_A)

    assert response.json()["summary"]["grading"][0]["name"] == "Final"


def test_chat_for_an_unknown_course_says_so_in_a_way_a_client_can_act_on(hosted):
    """A forgotten course is routine after a scale to zero, not an error."""
    response = hosted.post(
        "/chat",
        json={"question": "When is the midterm?", "course_id": 4242},
        headers=headers(INSTALL_A),
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "no_course_data"


def test_a_forgotten_course_comes_back_after_a_re_ingest(hosted):
    """The server losing its vector store has to be invisible to the user."""
    import src.store
    import src.tenancy

    with patch("src.ingestion._summarize", return_value=None):
        ingest(hosted, INSTALL_A, 555, SYLLABUS_A)

    # Simulate the container restarting with an empty disk.
    tenant = src.tenancy.tenant_key(INSTALL_A, "canvas.asu.edu")
    src.store.delete_course(555, tenant)
    src.tenancy.registry.clear()

    gone = hosted.post(
        "/chat",
        json={"question": "When is the midterm?", "course_id": 555},
        headers=headers(INSTALL_A),
    )
    assert gone.status_code == 404

    with patch("src.ingestion._summarize", return_value=None):
        ingest(hosted, INSTALL_A, 555, SYLLABUS_A)

    with patch("src.generation.get_provider") as provider:
        provider.return_value.chat.return_value = "The midterm is March 11."
        again = hosted.post(
            "/chat",
            json={"question": "When is the midterm?", "course_id": 555},
            headers=headers(INSTALL_A),
        )

    assert again.status_code == 200
    assert "March 11" in " ".join(s["content"] for s in again.json()["sources"])

    src.store.reset_stores()


def test_hosted_ingestion_without_an_install_id_is_refused(hosted):
    response = hosted.post(
        "/ingest/text",
        json={
            "course_id": 12345,
            "course_name": "A Course",
            "syllabus_text": SYLLABUS_A,
        },
    )

    assert response.status_code == 403


def test_a_malformed_install_id_is_treated_as_no_install_id(hosted):
    response = hosted.post(
        "/ingest/text",
        json={
            "course_id": 12345,
            "course_name": "A Course",
            "syllabus_text": SYLLABUS_A,
        },
        headers={"X-Install-Id": "../../etc/passwd"},
    )

    assert response.status_code == 403


def test_ingesting_a_demo_id_cannot_reach_the_bundled_course(hosted):
    """A real course can share an id with a sample, so this must be allowed. What
    protects the sample is that the write goes to the caller's own namespace."""
    import src.store
    import src.tenancy

    with patch("src.ingestion._summarize", return_value=None):
        response = ingest(hosted, INSTALL_A, 800_000, SYLLABUS_A)

    assert response.status_code == 200

    tenant = src.tenancy.tenant_key(INSTALL_A, "canvas.asu.edu")
    from src.retrieval import has_course_data

    assert has_course_data(800_000, tenant)
    # The shared namespace, where the bundled course lives, is untouched.
    assert not has_course_data(800_000, src.tenancy.DEFAULT_TENANT)

    src.store.reset_stores()


def test_a_real_course_above_the_demo_band_is_not_refused(hosted):
    """Canvas ids run to six and seven digits, so 881003 is an ordinary course."""
    with patch("src.ingestion._summarize", return_value=None):
        response = ingest(hosted, INSTALL_A, 881_003, SYLLABUS_A)

    assert response.status_code == 200
    assert response.json()["chunks_created"] > 0


def test_canvas_token_ingestion_stays_closed_on_a_hosted_server(hosted):
    """The token would be the operator's, so a stranger must not drive it."""
    response = hosted.post("/ingest/800", headers=headers(INSTALL_A))

    assert response.status_code == 403


def ask(client, install_id, course_id=333, question="When is the midterm?"):
    with patch("src.generation.get_provider") as provider:
        provider.return_value.chat.return_value = "The midterm is March 11."
        return client.post(
            "/chat",
            json={"question": question, "course_id": course_id},
            headers=headers(install_id),
        )


def test_running_out_of_daily_questions_says_when_it_resets(hosted):
    import src.budget

    with patch("src.ingestion._summarize", return_value=None):
        ingest(hosted, INSTALL_A, 333, SYLLABUS_A)

    src.budget.budget.install_chats = 2

    assert ask(hosted, INSTALL_A).status_code == 200
    assert ask(hosted, INSTALL_A).status_code == 200

    refused = ask(hosted, INSTALL_A)
    assert refused.status_code == 429

    detail = refused.json()["detail"]
    assert detail["code"] == "install_quota"
    assert detail["retry_at"]
    # The message has to tell a student their own work is still there.
    assert "still here" in detail["detail"]


def test_one_student_out_of_questions_does_not_block_another(hosted):
    import src.budget

    with patch("src.ingestion._summarize", return_value=None):
        ingest(hosted, INSTALL_A, 333, SYLLABUS_A)
        ingest(hosted, INSTALL_B, 333, SYLLABUS_B)

    src.budget.budget.install_chats = 1

    assert ask(hosted, INSTALL_A).status_code == 200
    assert ask(hosted, INSTALL_A).status_code == 429
    assert ask(hosted, INSTALL_B).status_code == 200


def test_the_shared_budget_running_dry_refuses_everyone(hosted):
    import src.budget

    with patch("src.ingestion._summarize", return_value=None):
        ingest(hosted, INSTALL_A, 333, SYLLABUS_A)

    src.budget.budget.global_tokens = 1

    refused = ask(hosted, INSTALL_A)
    assert refused.status_code == 429
    assert refused.json()["detail"]["code"] == "global_budget"


def test_a_caller_with_their_own_key_is_not_charged_the_shared_budget(hosted):
    import src.budget

    with patch("src.ingestion._summarize", return_value=None):
        ingest(hosted, INSTALL_A, 333, SYLLABUS_A)

    # Nothing is left in the shared budget, so a charged request would be refused.
    spent_before = src.budget.budget.snapshot()["tokens_today"]
    src.budget.budget.global_tokens = spent_before + 1

    with patch("src.api.build_provider_with_key") as build:
        build.return_value.chat.return_value = "The midterm is March 11."
        response = hosted.post(
            "/chat",
            json={"question": "When is the midterm?", "course_id": 333},
            headers={**headers(INSTALL_A), "X-LLM-Key": "gsk_someones_own_key"},
        )

    assert response.status_code == 200
    assert src.budget.budget.snapshot()["tokens_today"] == spent_before


def test_an_exhausted_budget_still_indexes_the_syllabus(hosted):
    """Embedding runs on local CPU, so only the facts have to wait for tomorrow."""
    import src.budget

    src.budget.budget.global_tokens = 1

    with patch("src.extraction.get_provider") as provider:
        response = ingest(hosted, INSTALL_A, 444, SYLLABUS_A)
        provider.assert_not_called()

    assert response.status_code == 200
    # Which limit was hit is reported, because "you have read a lot today" and
    # "the whole service is out" need different things said to the student.
    assert response.json()["extraction"] == "deferred_global_budget"
    assert response.json()["chunks_created"] > 0

    src.budget.budget.global_tokens = 10_000_000
    assert ask(hosted, INSTALL_A, course_id=444).status_code == 200


def test_running_out_of_personal_ingests_is_reported_as_such(hosted):
    """Not the same situation as the shared budget running dry, and saying so
    matters: a student with six courses hit this on their own timetable."""
    import src.budget

    src.budget.budget.install_ingests = 1

    # Extraction is stubbed to succeed rather than to return nothing, because
    # "nothing came out" is now reported as a failure in its own right and would
    # hide the quota answer this test is about.
    with patch("src.ingestion._summarize", side_effect=save_a_summary):
        first = ingest(hosted, INSTALL_A, 4101, SYLLABUS_A)
        second = ingest(hosted, INSTALL_A, 4102, SYLLABUS_A)

    assert first.json()["extraction"] == "extracted"
    assert second.json()["extraction"] == "deferred_install_quota"
    # The syllabus is still indexed either way, because embedding costs nothing.
    assert second.json()["chunks_created"] > 0


def test_the_daily_ingest_allowance_covers_a_real_timetable(hosted):
    """Five or six courses plus a few re-reads. It was 4, which is fewer courses
    than a student has."""
    from src.config import INSTALL_DAILY_INGESTS

    assert INSTALL_DAILY_INGESTS >= 12


def test_metrics_reports_the_budget_and_how_many_installs_are_live(hosted):
    with patch("src.ingestion._summarize", return_value=None):
        ingest(hosted, INSTALL_A, 333, SYLLABUS_A)
        ingest(hosted, INSTALL_B, 333, SYLLABUS_B)

    snapshot = hosted.get("/metrics").json()

    assert snapshot["mode"] == {"demo": False, "hosted": True}
    assert snapshot["budget"]["global_budget"] > 0
    assert snapshot["budget"]["resets_at"]
    assert snapshot["tenants"]["distinct"] == 2
    assert snapshot["tenants"]["live_collections"] == 2


def test_canvas_due_dates_replace_the_ones_the_model_guessed(hosted):
    """The model read a sentence. Canvas has the actual timestamp."""
    from src.extraction import CourseSummary, KeyDate

    guessed = CourseSummary(
        course_id=666,
        course_name="A Course",
        key_dates=[
            # Wrong date for something Canvas knows about, plus a holiday it does not.
            KeyDate(title="Project 2", date="2026-04-01", kind="assignment"),
            KeyDate(title="Spring Break", date="2026-03-08", kind="holiday"),
        ],
    )

    with patch("src.extraction.extract_summary", return_value=guessed):
        response = ingest(
            hosted,
            INSTALL_A,
            666,
            SYLLABUS_A,
            assignments=[
                {
                    "name": "Project 2",
                    "due_at": "2026-04-15T23:59:00Z",
                    "points_possible": 100,
                }
            ],
        )

    dates = {d["title"]: d["date"] for d in response.json()["summary"]["key_dates"]}

    assert dates["Project 2"] == "2026-04-15"
    assert dates["Spring Break"] == "2026-03-08"


def test_scraped_assignments_are_indexed_alongside_the_syllabus(hosted):
    with patch("src.ingestion._summarize", return_value=None):
        response = ingest(
            hosted,
            INSTALL_A,
            999,
            SYLLABUS_A,
            assignments=[
                {"name": "Project 2", "due_at": "2026-04-15", "points_possible": 100}
            ],
        )

    assert response.status_code == 200

    with patch("src.generation.get_provider") as provider:
        provider.return_value.chat.return_value = "ok"
        chat = hosted.post(
            "/chat",
            json={"question": "When is Project 2 due?", "course_id": 999},
            headers=headers(INSTALL_A),
        )

    assert "Project 2" in " ".join(s["content"] for s in chat.json()["sources"])


def test_a_failed_generation_gives_the_budget_back(hosted):
    """The dead model charged the shared budget for answers nobody received."""
    import src.budget

    with patch("src.ingestion._summarize", return_value=None):
        ingest(hosted, INSTALL_A, 555, SYLLABUS_A)

    spent_before = src.budget.budget.snapshot()["tokens_today"]

    with patch("src.api.generate_answer", side_effect=RuntimeError("model is gone")):
        response = hosted.post(
            "/chat",
            json={"question": "When is the midterm?", "course_id": 555},
            headers=headers(INSTALL_A),
        )

    assert response.status_code == 500
    assert src.budget.budget.snapshot()["tokens_today"] == spent_before


def test_a_stream_that_never_starts_gives_the_budget_back(hosted):
    import src.budget

    with patch("src.ingestion._summarize", return_value=None):
        ingest(hosted, INSTALL_A, 556, SYLLABUS_A)

    spent_before = src.budget.budget.snapshot()["tokens_today"]

    with patch("src.api.generate_answer_stream", side_effect=RuntimeError("model is gone")):
        response = hosted.post(
            "/chat/stream",
            json={"question": "When is the midterm?", "course_id": 556},
            headers=headers(INSTALL_A),
        )

    assert response.status_code == 500
    assert src.budget.budget.snapshot()["tokens_today"] == spent_before
