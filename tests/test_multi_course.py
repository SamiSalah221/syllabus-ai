"""One question over several courses, with real storage and retrieval."""

import json
import logging
from unittest.mock import MagicMock, patch

from tests.test_hosted import (
    INSTALL_A,
    INSTALL_B,
    SYLLABUS_A,
    SYLLABUS_B,
    headers,
    hosted,  # noqa: F401 - the fixture
)

ASU = "canvas.asu.edu"
ADDED = "added.syllabusai"


def add(client, install, course_id, text, host=ASU):
    with patch("src.ingestion._summarize", return_value=None):
        response = client.post(
            "/ingest/text",
            json={"course_id": course_id, "course_name": "x", "syllabus_text": text},
            headers=headers(install, host),
        )
    assert response.status_code == 200


def ref(course_id, host=ASU, name="CSE 340"):
    return {"course_id": course_id, "canvas_host": host, "course_name": name}


def ask(client, courses, install=INSTALL_A, answer="ok", session="s"):
    provider = MagicMock()
    provider.chat.return_value = answer
    with patch("src.generation.get_provider", return_value=provider):
        response = client.post(
            "/chat/courses",
            json={"question": "When is the midterm?", "session_id": session,
                  "courses": courses},
            headers={"X-Install-Id": install} if install else {},
        )
    return response, provider


def events(response):
    return [
        line[6:] if line == "data: [DONE]" else json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def stream(client, courses, pieces, install=INSTALL_A):
    provider = MagicMock()
    provider.stream.return_value = pieces
    with patch("src.generation.get_provider", return_value=provider):
        return client.post(
            "/chat/courses/stream",
            json={"question": "When is the midterm?", "courses": courses},
            headers={"X-Install-Id": install},
        )


def spent():
    import src.budget

    return src.budget.budget.snapshot()["tokens_today"]


def test_the_same_course_id_on_two_hosts_is_two_courses(hosted):  # noqa: F811
    add(hosted, INSTALL_A, 12345, SYLLABUS_A)
    add(hosted, INSTALL_A, 12345, SYLLABUS_B, ADDED)

    response, provider = ask(
        hosted, [ref(12345, name="CSE 340"), ref(12345, ADDED, "BIO 201")]
    )

    assert response.status_code == 200
    sources = response.json()["sources"]
    by_name = {s["course_name"]: s["content"] for s in sources}
    assert "March 11" in by_name["CSE 340"]
    assert "April 2" in by_name["BIO 201"]
    assert {s["course_id"] for s in sources} == {12345}

    messages = provider.chat.call_args.args[0]
    assert "Name the course for every fact" in messages[0]["content"]
    assert "[Source 1 - " in messages[-1]["content"]
    assert "CSE 340 (Syllabus)]" in messages[-1]["content"]
    assert "- BIO 201" in messages[-1]["content"]


def test_another_installs_course_is_never_read(hosted):  # noqa: F811
    add(hosted, INSTALL_A, 1, SYLLABUS_A)
    add(hosted, INSTALL_B, 2, SYLLABUS_B)

    response, provider = ask(hosted, [ref(1), ref(2)])

    assert response.status_code == 404
    assert response.json()["detail"]["missing"] == [
        {"course_id": 2, "canvas_host": ASU}
    ]
    provider.chat.assert_not_called()

    response, provider = ask(hosted, [ref(2)], install=INSTALL_B)
    assert "March 11" not in provider.chat.call_args.args[0][-1]["content"]


def test_missing_courses_are_listed_and_cost_nothing(hosted):  # noqa: F811
    import src.budget

    add(hosted, INSTALL_A, 1, SYLLABUS_A)
    before = spent()
    src.budget.budget.install_chats = 1

    for route in ("/chat/courses", "/chat/courses/stream"):
        response = hosted.post(
            route,
            json={"question": "q", "courses": [ref(1), ref(2), ref(3, ADDED)]},
            headers={"X-Install-Id": INSTALL_A},
        )
        assert response.status_code == 404
        detail = response.json()["detail"]
        assert detail["code"] == "no_course_data"
        assert detail["detail"]
        assert detail["missing"] == [
            {"course_id": 2, "canvas_host": ASU},
            {"course_id": 3, "canvas_host": ADDED},
        ]

    assert spent() == before
    # The daily question count was not touched either.
    assert ask(hosted, [ref(1)])[0].status_code == 200


def test_no_valid_install_id_is_refused(hosted):  # noqa: F811
    for install in (None, "../../etc/passwd"):
        response, _ = ask(hosted, [ref(1)], install=install)
        assert response.status_code == 403


def test_the_course_list_is_bounded(hosted):  # noqa: F811
    assert ask(hosted, [])[0].status_code == 422
    assert ask(hosted, [ref(i) for i in range(16)])[0].status_code == 422
    assert ask(hosted, [ref(1, name="x" * 501)])[0].status_code == 422


def test_every_course_gets_a_passage_within_the_candidate_cap(hosted):  # noqa: F811
    from src.retrieval import CourseScope, retrieve_across
    from src.tenancy import tenant_key

    scopes = []
    for course_id in range(1, 16):
        add(hosted, INSTALL_A, course_id, SYLLABUS_A)
        scopes.append(CourseScope(course_id, f"C{course_id}", tenant_key(INSTALL_A, ASU)))

    chunks = retrieve_across("When is the midterm?", scopes)

    assert sorted(c.metadata["course_id"] for c in chunks) == list(range(1, 16))


def test_candidates_and_passages_scale_with_the_course_count():
    from src.config import CANDIDATE_K, MULTI_CANDIDATE_K, RETRIEVAL_K
    from src.retrieval import candidates_per_course, passages_for

    assert candidates_per_course(1) == CANDIDATE_K
    for n in range(1, 16):
        assert candidates_per_course(n) >= 1
        if n > 1:
            assert n * candidates_per_course(n) <= MULTI_CANDIDATE_K
        assert n <= passages_for(n) <= 15
    assert passages_for(1) == RETRIEVAL_K


def test_retrieval_without_the_reranker_still_covers_every_course(hosted, monkeypatch):  # noqa: F811
    import src.retrieval

    monkeypatch.setattr(src.retrieval, "RERANK_ENABLED", False)
    add(hosted, INSTALL_A, 1, SYLLABUS_A)
    add(hosted, INSTALL_A, 2, SYLLABUS_B)

    response, _ = ask(hosted, [ref(1), ref(2)])

    assert {s["course_id"] for s in response.json()["sources"]} == {1, 2}


def test_follow_ups_remember_and_stay_apart_from_single_course_chat(hosted):  # noqa: F811
    from src.api import conversations

    conversations.clear()
    add(hosted, INSTALL_A, 1, SYLLABUS_A)

    ask(hosted, [ref(1)], answer="First answer (Source 1).")
    _, provider = ask(hosted, [ref(1)])

    history = [m["content"] for m in provider.chat.call_args.args[0]]
    assert "First answer." in history

    single = MagicMock()
    single.chat.return_value = "ok"
    with patch("src.generation.get_provider", return_value=single):
        hosted.post(
            "/chat",
            json={"question": "q", "course_id": 1, "session_id": "s"},
            headers=headers(INSTALL_A),
        )
    assert len(single.chat.call_args.args[0]) == 2

    # Another install under the same session id starts from nothing.
    add(hosted, INSTALL_B, 1, SYLLABUS_B)
    _, other = ask(hosted, [ref(1)], install=INSTALL_B)
    assert len(other.chat.call_args.args[0]) == 2
    assert INSTALL_A not in " ".join(conversations)
    conversations.clear()


def test_the_stream_has_the_same_events_and_no_marks(hosted):  # noqa: F811
    add(hosted, INSTALL_A, 1, SYLLABUS_A)

    response = stream(hosted, [ref(1)], ["March 11 \u3010Sou", "rce 1\u3011", "."])

    seen = events(response)
    assert seen[0]["type"] == "sources"
    assert seen[0]["sources"][0]["course_id"] == 1
    assert seen[0]["sources"][0]["course_name"] == "CSE 340"
    assert "".join(e["content"] for e in seen[1:-1]) == "March 11."
    assert seen[-1] == "[DONE]"


def test_the_single_course_answers_are_stripped_too(hosted):  # noqa: F811
    add(hosted, INSTALL_A, 1, SYLLABUS_A)
    provider = MagicMock()
    provider.chat.return_value = "March 11 *(Source 1)*."
    provider.stream.return_value = ["March 11 [Sour", "ce 1]."]

    with patch("src.generation.get_provider", return_value=provider):
        body = {"question": "q", "course_id": 1}
        plain = hosted.post("/chat", json=body, headers=headers(INSTALL_A))
        streamed = hosted.post("/chat/stream", json=body, headers=headers(INSTALL_A))

    assert plain.json()["answer"] == "March 11."
    seen = events(streamed)
    assert "".join(e["content"] for e in seen[1:-1]) == "March 11."


def test_failures_give_the_budget_back(hosted):  # noqa: F811
    add(hosted, INSTALL_A, 1, SYLLABUS_A)
    before = spent()
    body = {"question": "q", "courses": [ref(1)]}
    who = {"X-Install-Id": INSTALL_A}

    with patch("src.api.generate_answer_across", side_effect=RuntimeError("gone")):
        assert hosted.post("/chat/courses", json=body, headers=who).status_code == 500
    with patch("src.api.generate_answer_stream_across", side_effect=RuntimeError("gone")):
        response = hosted.post("/chat/courses/stream", json=body, headers=who)
        assert response.status_code == 500
    assert spent() == before

    def dead():
        raise RuntimeError("gone")
        yield

    response = stream(hosted, [ref(1)], dead())
    assert any(e != "[DONE]" and e["type"] == "error" for e in events(response))
    assert spent() == before


def test_more_passages_are_charged_as_more_and_quotas_apply(hosted):  # noqa: F811
    import src.budget
    from src.budget import estimate_chat_cost

    assert estimate_chat_cost("q", 15) > estimate_chat_cost("q", 5)
    assert estimate_chat_cost("q", 3) == estimate_chat_cost("q")

    add(hosted, INSTALL_A, 1, SYLLABUS_A)
    src.budget.budget.install_chats = 1

    assert ask(hosted, [ref(1)])[0].status_code == 200
    assert ask(hosted, [ref(1)])[0].json()["detail"]["code"] == "install_quota"


def test_every_route_logs_usage_without_saying_who_or_what(hosted, caplog):  # noqa: F811
    from src.extraction import CourseSummary, KeyDate

    summary = CourseSummary(
        course_id=1, course_name="Secret Course",
        key_dates=[KeyDate(title="Midterm", date="2026-03-11")],
    ).model_dump(mode="json")
    provider = MagicMock()
    provider.chat.return_value = "ok"
    provider.stream.return_value = ["ok"]
    who = headers(INSTALL_A)
    one = {"question": "zebra question", "course_id": 1}
    many = {"question": "zebra question", "courses": [ref(1, name="Secret Course")]}

    with caplog.at_level(logging.INFO, logger="src.usage"):
        with patch("src.generation.get_provider", return_value=provider):
            hosted.post(
                "/ingest/text",
                json={"course_id": 1, "course_name": "Secret Course",
                      "syllabus_text": SYLLABUS_A, "summary": summary},
                headers=who,
            )
            with patch("src.ingestion._summarize", return_value=None):
                hosted.post(
                    "/ingest/files",
                    data={"course_id": 1, "course_name": "Secret Course",
                          "extra_text": SYLLABUS_A},
                    files=[("files", ("a.pdf", b"nonsense", "application/pdf"))],
                    headers=who,
                )
            hosted.post("/chat", json=one, headers=who)
            hosted.post("/chat/stream", json=one, headers=who)
            hosted.post("/chat/courses", json=many, headers=who)
            hosted.post("/chat/courses/stream", json=many, headers=who)
            # The file ingest above replaced the facts, so put them back.
            hosted.post(
                "/ingest/text",
                json={"course_id": 1, "course_name": "Secret Course",
                      "syllabus_text": SYLLABUS_A, "summary": summary},
                headers=who,
            )
            assert hosted.get("/courses/1/deadlines.ics", headers=who).status_code == 200

    lines = [r.getMessage() for r in caplog.records if r.name == "src.usage"]
    assert [line.split()[1].split("=")[1] for line in lines] == [
        "ingest", "ingest", "chat", "chat", "chat_all", "chat_all", "ingest", "calendar",
    ]
    assert len({line.split()[2] for line in lines}) == 1
    for secret in (INSTALL_A, ASU, "Secret Course", "zebra"):
        assert secret not in " ".join(lines)
