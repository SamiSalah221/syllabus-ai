import time

from fastapi.testclient import TestClient

from src.api import app
from src.observability import Metrics, Timer

client = TestClient(app)


def test_timer_records_named_stages():
    timer = Timer()

    with timer.time("retrieval"):
        time.sleep(0.01)
    with timer.time("generation"):
        time.sleep(0.01)

    stages = timer.as_dict()
    assert set(stages) == {"retrieval", "generation"}
    assert stages["retrieval"] >= 9  # allow for clock granularity


def test_timer_records_a_stage_even_when_it_raises():
    timer = Timer()

    try:
        with timer.time("generation"):
            raise RuntimeError("provider died")
    except RuntimeError:
        pass

    # A stage that failed is exactly the one worth having a duration for.
    assert "generation" in timer.as_dict()


def test_metrics_counts_requests_and_server_errors():
    m = Metrics()
    m.record("/chat", 200, 10.0)
    m.record("/chat", 500, 20.0)
    m.record("/health", 404, 1.0)

    snapshot = m.snapshot()
    assert snapshot["requests"] == 3
    # Only 5xx counts as an error. A 404 is a normal answer to a bad request.
    assert snapshot["errors"] == 1
    assert snapshot["error_rate"] == round(1 / 3, 4)
    assert snapshot["by_path"]["/chat"] == 2


def test_metrics_percentiles():
    m = Metrics()
    for value in range(1, 101):
        m.record("/chat", 200, float(value))

    latency = m.snapshot()["latency_ms"]
    assert latency["samples"] == 100
    assert latency["p50"] == 50.0
    assert latency["p95"] == 95.0
    assert latency["max"] == 100.0


def test_metrics_window_is_bounded():
    from src.observability import WINDOW

    m = Metrics()
    for value in range(WINDOW + 250):
        m.record("/chat", 200, float(value))

    # Counters keep counting, but the latency window stays fixed size.
    assert m.snapshot()["requests"] == WINDOW + 250
    assert m.snapshot()["latency_ms"]["samples"] == WINDOW


def test_metrics_of_an_empty_process_does_not_divide_by_zero():
    snapshot = Metrics().snapshot()
    assert snapshot["error_rate"] == 0.0
    assert snapshot["latency_ms"]["p95"] == 0.0


def test_metrics_endpoint_reports_traffic():
    client.get("/health")
    response = client.get("/metrics")

    assert response.status_code == 200
    data = response.json()
    assert data["requests"] >= 1
    assert "p95" in data["latency_ms"]


def test_every_response_carries_a_request_id():
    response = client.get("/health")

    assert response.headers.get("X-Request-ID")
    assert len(response.headers["X-Request-ID"]) == 8


def test_question_longer_than_the_limit_is_rejected():
    from src.config import MAX_QUESTION_CHARS

    response = client.post(
        "/chat",
        json={"question": "x" * (MAX_QUESTION_CHARS + 1), "course_id": 1},
    )
    assert response.status_code == 422


def test_empty_question_is_rejected():
    response = client.post("/chat", json={"question": "", "course_id": 1})
    assert response.status_code == 422


def test_syllabus_longer_than_the_limit_is_rejected():
    from src.config import MAX_SYLLABUS_CHARS

    response = client.post(
        "/ingest/text",
        json={
            "course_id": 1,
            "course_name": "CSE 310",
            "syllabus_text": "x" * (MAX_SYLLABUS_CHARS + 1),
        },
    )
    assert response.status_code == 422
