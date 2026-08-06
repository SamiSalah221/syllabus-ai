"""Demo mode.

A public deployment should be able to show what the project does without handing
strangers the keys. In demo mode the Canvas endpoints and arbitrary ingestion are
closed, and the only courses that exist are the syllabi that ship with the
repository, loaded once at startup.

The corpus is the same one the evaluation harness uses, which is deliberate: what
a visitor tries is what the published numbers were measured on.
"""

import logging
import shutil
from pathlib import Path

from src.config import DEMO_COURSE_BASE
from src.extraction import SUMMARY_DIR, load_summary, summary_path
from src.ingestion import ingest_from_text
from src.retrieval import has_course_data

logger = logging.getLogger(__name__)

__all__ = ["DEMO_COURSE_BASE", "DEMO_COURSES", "demo_courses", "preload"]

# Summaries generated ahead of time and shipped with the image. A hosted demo
# scales to zero, so its filesystem is thrown away and rebuilt on every cold
# start. Without these, each cold start would spend five LLM calls re-extracting
# facts that never change.
BAKED_SUMMARIES = Path(__file__).parent.parent / "data" / "demo_summaries"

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

        restored = restore_baked_summary(course_id)

        text = path.read_text(encoding="utf-8")
        # Only pay for extraction if there is no summary to restore and none was
        # left behind by an earlier run.
        needs_summary = not restored and load_summary(course_id) is None
        ingest_from_text(course_id, title, text, summarize=needs_summary)

        ingested += 1
        logger.info(f"Preloaded demo course {course_id}: {title}")

    if ingested:
        # This process just wrote these collections and is about to serve reads
        # from them, which is exactly the case Chroma gets wrong. Without this,
        # roughly one of the five courses answers with a 500 for as long as the
        # container lives, and a visitor picking that one sees a broken demo.
        from src.store import reopen_chroma

        reopen_chroma()

    return ingested


def restore_baked_summary(course_id: int) -> bool:
    """Copy a pre-generated summary into place. Returns whether one was found."""
    source = BAKED_SUMMARIES / f"course_{course_id}.json"
    if not source.exists():
        return False

    try:
        SUMMARY_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, summary_path(course_id))
        return True
    except Exception as e:
        # Falling back to extracting it is slower but still correct.
        logger.warning(f"Could not restore the baked summary for {course_id}: {e}")
        return False
