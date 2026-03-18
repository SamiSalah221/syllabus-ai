import logging
from dataclasses import dataclass, field

from bs4 import BeautifulSoup
from canvasapi import Canvas

from src.config import CANVAS_API_KEY, CANVAS_API_URL

logger = logging.getLogger(__name__)


@dataclass
class CourseInfo:
    id: int
    name: str
    code: str


@dataclass
class SyllabusData:
    course_id: int
    course_name: str
    syllabus_text: str
    assignments: list[dict] = field(default_factory=list)


def _get_canvas() -> Canvas:
    if not CANVAS_API_URL or not CANVAS_API_KEY:
        raise ValueError(
            "CANVAS_API_URL and CANVAS_API_KEY must be set in environment variables. "
            "See .env.example for details."
        )
    return Canvas(CANVAS_API_URL, CANVAS_API_KEY)


def _html_to_text(html: str) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    return soup.get_text(separator="\n", strip=True)


def get_user_courses() -> list[CourseInfo]:
    canvas = _get_canvas()
    courses = canvas.get_courses(enrollment_state="active")
    result = []
    for course in courses:
        try:
            result.append(
                CourseInfo(
                    id=course.id,
                    name=getattr(course, "name", f"Course {course.id}"),
                    code=getattr(course, "course_code", ""),
                )
            )
        except Exception as e:
            logger.warning(f"Skipping course {course.id}: {e}")
    return result


def get_syllabus(course_id: int) -> SyllabusData:
    canvas = _get_canvas()
    course = canvas.get_course(course_id, include=["syllabus_body"])

    syllabus_html = getattr(course, "syllabus_body", "") or ""
    syllabus_text = _html_to_text(syllabus_html)

    assignments = _get_assignments(course)

    return SyllabusData(
        course_id=course_id,
        course_name=getattr(course, "name", f"Course {course_id}"),
        syllabus_text=syllabus_text,
        assignments=assignments,
    )


def _get_assignments(course) -> list[dict]:
    assignments = []
    try:
        for assignment in course.get_assignments():
            assignments.append(
                {
                    "name": getattr(assignment, "name", ""),
                    "due_at": getattr(assignment, "due_at", None),
                    "description": _html_to_text(
                        getattr(assignment, "description", "") or ""
                    ),
                    "points_possible": getattr(assignment, "points_possible", None),
                }
            )
    except Exception as e:
        logger.warning(f"Could not fetch assignments: {e}")
    return assignments
