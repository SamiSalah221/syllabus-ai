"""Demo mode.

A public deployment should be able to show what the project does without handing
strangers the keys. In demo mode the Canvas endpoints and arbitrary ingestion are
closed, and the only courses that exist are the syllabi that ship with the
repository, loaded once at startup.

The corpus is the same one the evaluation harness uses, which is deliberate: what
a visitor tries is what the published numbers were measured on.
"""

import logging

from src.extraction import load_summary
from src.ingestion import ingest_from_text
from src.retrieval import has_course_data

logger = logging.getLogger(__name__)

# Ids well outside anything a real Canvas course would use.
DEMO_COURSE_BASE = 800_000

# Titles a visitor sees, rather than a filename.
DEMO_COURSES = {
    "cse310_data_structures.txt": "CSE 310: Data Structures and Algorithms",
    "mat267_calculus.txt": "MAT 267: Calculus for Engineers III",
    "eng101_composition.txt": "ENG 101: First Year Composition",
    "bio201_anatomy.txt": "BIO 201: Human Anatomy and Physiology I",
    "cse360_software_engineering.txt": "CSE 360: Introduction to Software Engineering",
}


def demo_courses() -> list[dict]:
    """The courses a visitor can ask about, in a stable order."""
    from evals.dataset import SYLLABI_DIR

    courses = []
    for index, (filename, title) in enumerate(sorted(DEMO_COURSES.items())):
        if not (SYLLABI_DIR / filename).exists():
            continue
        courses.append(
            {
                "id": DEMO_COURSE_BASE + index,
                "name": title,
                "code": filename.split("_")[0].upper(),
            }
        )
    return courses


def preload() -> int:
    """Ingest the bundled syllabi if they are not already indexed.

    Safe to call on every startup. Returns how many courses were ingested this
    time, which is zero on a warm restart.
    """
    from evals.dataset import SYLLABI_DIR

    ingested = 0
    for index, (filename, title) in enumerate(sorted(DEMO_COURSES.items())):
        path = SYLLABI_DIR / filename
        if not path.exists():
            logger.warning(f"Demo syllabus missing, skipping: {filename}")
            continue

        course_id = DEMO_COURSE_BASE + index
        if has_course_data(course_id):
            continue

        text = path.read_text(encoding="utf-8")
        # Summaries power the course facts panel, so they are worth the one call.
        ingest_from_text(course_id, title, text, summarize=load_summary(course_id) is None)
        ingested += 1
        logger.info(f"Preloaded demo course {course_id}: {title}")

    return ingested
