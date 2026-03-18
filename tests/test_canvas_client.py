from unittest.mock import MagicMock, patch

from src.canvas_client import _html_to_text, get_user_courses


def test_html_to_text_basic():
    html = "<p>Hello <strong>world</strong></p>"
    result = _html_to_text(html)
    assert "Hello" in result
    assert "world" in result
    assert "<p>" not in result


def test_html_to_text_empty():
    assert _html_to_text("") == ""
    assert _html_to_text(None) == ""


def test_html_to_text_complex():
    html = """
    <h1>Course Policies</h1>
    <ul>
        <li>Attendance: 10%</li>
        <li>Midterm: 30%</li>
        <li>Final: 60%</li>
    </ul>
    """
    result = _html_to_text(html)
    assert "Attendance" in result
    assert "Midterm" in result
    assert "Final" in result


@patch("src.canvas_client._get_canvas")
def test_get_user_courses(mock_get_canvas):
    mock_canvas = MagicMock()
    mock_get_canvas.return_value = mock_canvas

    mock_course = MagicMock()
    mock_course.id = 123
    mock_course.name = "Intro to CS"
    mock_course.course_code = "CS101"

    mock_canvas.get_courses.return_value = [mock_course]

    courses = get_user_courses()
    assert len(courses) == 1
    assert courses[0].id == 123
    assert courses[0].name == "Intro to CS"
    assert courses[0].code == "CS101"


@patch("src.canvas_client._get_canvas")
def test_get_user_courses_empty(mock_get_canvas):
    mock_canvas = MagicMock()
    mock_get_canvas.return_value = mock_canvas
    mock_canvas.get_courses.return_value = []

    courses = get_user_courses()
    assert len(courses) == 0
