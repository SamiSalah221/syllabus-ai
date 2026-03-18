from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from src.api import app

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
