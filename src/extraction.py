"""Pull structured facts out of a syllabus.

Retrieval answers questions one at a time. Some things are more useful as
structured data: every deadline at once so they can go in a calendar, and the
grading breakdown so a student can work out what they need on the final.

The model is asked for strict JSON and the result is validated with pydantic. A
malformed reply gets one retry with the validation error attached, which is
usually enough. Extraction failing is never allowed to fail an ingestion, because
answering questions is the part that matters.
"""

import json
import logging
import re
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from src.config import DATA_DIR, EXTRACTION_MAX_CHARS
from src.llm import ProviderBusy, get_provider
from src.tenancy import DEFAULT_TENANT

logger = logging.getLogger(__name__)

SUMMARY_DIR = DATA_DIR / "summaries"

DateKind = Literal["exam", "assignment", "holiday", "deadline", "other"]


class KeyDate(BaseModel):
    title: str
    date: str = Field(description="ISO 8601 date, YYYY-MM-DD")
    kind: DateKind = "other"
    detail: str | None = None

    @field_validator("date")
    @classmethod
    def must_be_iso_date(cls, value: str) -> str:
        # A date that will not parse is worse than no date, because it silently
        # produces a calendar entry in the wrong year.
        date.fromisoformat(value)
        return value


class GradeComponent(BaseModel):
    name: str
    weight_percent: float = Field(ge=0, le=100)


class CourseSummary(BaseModel):
    course_id: int
    course_name: str = ""
    key_dates: list[KeyDate] = Field(default_factory=list)
    grading: list[GradeComponent] = Field(default_factory=list)
    late_policy: str | None = None
    office_hours: str | None = None
    contact: str | None = None

    @property
    def grading_total(self) -> float:
        return round(sum(c.weight_percent for c in self.grading), 2)


EXTRACTION_PROMPT = """You extract structured facts from a course syllabus.

Return strict JSON only, with no prose and no code fence. Use this shape:

{
  "key_dates": [
    {"title": "Midterm Exam", "date": "2026-03-11", "kind": "exam", "detail": "during class time"}
  ],
  "grading": [
    {"name": "Midterm Exam", "weight_percent": 25}
  ],
  "late_policy": "one sentence, or null",
  "office_hours": "as written, or null",
  "contact": "instructor email, or null"
}

Rules:
- "kind" is one of exam, assignment, holiday, deadline, other.
- Dates must be ISO 8601, YYYY-MM-DD. If a date has no year, infer it from the
  term stated in the syllabus. If you cannot determine a real date, leave that
  entry out entirely rather than guessing.
- Only include facts that appear in the syllabus. Never invent a date or a
  percentage.
- If the syllabus does not state something, use null or an empty list."""


# The head of a syllabus is almost always the part that names the instructor,
# the meeting times, and the contact details, so it is kept whole.
HEAD_CHARS = 3000

# How many lines either side of an interesting line to carry along, so a table
# row keeps the heading that explains it.
CONTEXT_LINES = 2

GRADING_WORDS = (
    "grade", "grading", "weight", "worth", "percent", "points", "breakdown",
    "assessment", "evaluation", "exam", "midterm", "final", "quiz", "homework",
    "assignment", "project", "participation", "attendance", "curve",
)

POLICY_WORDS = (
    "late", "extension", "make up", "makeup", "office hour", "email", "contact",
    "academic integrity", "accommodation", "absence",
)

MONTHS = (
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
    "jan ", "feb ", "mar ", "apr ", "jun ", "jul ", "aug ", "sep ", "oct ",
    "nov ", "dec ",
)

_DATE_SHAPE = re.compile(r"\b\d{1,2}[/-]\d{1,2}\b|\b20\d\d-\d\d-\d\d\b")


def _strength(line: str) -> int:
    """How strongly a line looks like an answer. Higher is taken first.

    The ranking matters more than it looks. Taking lines in document order
    instead lets the boilerplate every syllabus opens with (integrity,
    accommodation, contact the office) spend the whole budget before the reader
    ever reaches the grading table, which is exactly the failure this is meant
    to fix. Measured: on a padded syllabus, first come first served found no
    grade components at all.
    """
    lowered = line.lower()

    # A percentage or a real date is the thing itself, not a mention of it.
    if "%" in line or _DATE_SHAPE.search(line):
        return 3
    if any(word in lowered for word in MONTHS) and any(ch.isdigit() for ch in line):
        return 3

    if any(word in lowered for word in GRADING_WORDS):
        return 2
    if any(word in lowered for word in POLICY_WORDS):
        return 1
    return 0


def select_segments(text: str, max_chars: int) -> str:
    """Choose which parts of a long syllabus to send for extraction.

    Cutting at a fixed number of characters is the obvious approach and it fails
    in a specific way: grading tables usually sit in the middle or at the end of
    a syllabus, past the cut, so a long document reliably yields zero grade
    components. That was seen on real courses.

    So the head is kept whole, and the rest of the budget goes to the lines that
    actually carry the answers, each with a couple of lines of context so a table
    row keeps its heading. Order is preserved, and a marker is left where text
    was dropped so the model is not misled into thinking the document is
    continuous.
    """
    if len(text) <= max_chars:
        return text

    # Taken by character rather than by line on purpose. A syllabus pasted as one
    # enormous paragraph has no line to stop at, and a line based head would
    # select nothing at all from it.
    head_chars = min(HEAD_CHARS, max_chars)
    head = text[:head_chars]

    lines = text[head_chars:].splitlines()
    budget = max_chars - len(head)

    scored = [(index, _strength(line)) for index, line in enumerate(lines)]
    # Strongest first, and within a strength keep document order so a table is
    # taken from the top rather than the middle.
    ordered = sorted(
        (item for item in scored if item[1] > 0),
        key=lambda item: (-item[1], item[0]),
    )

    keep: set[int] = set()
    for index, _ in ordered:
        window = range(
            max(0, index - CONTEXT_LINES), min(len(lines), index + CONTEXT_LINES + 1)
        )
        cost = sum(len(lines[i]) + 1 for i in window if i not in keep)
        if cost > budget:
            # A later line may still be cheap enough, so keep looking rather
            # than stopping at the first thing that does not fit.
            continue

        keep.update(window)
        budget -= cost

    if not keep:
        # Nothing in the tail looked like an answer, so spend the budget the
        # ordinary way rather than sending only the head.
        return text[:max_chars]

    selected: list[str] = [head]
    previous = -1
    for index in sorted(keep):
        if index != previous + 1:
            selected.append("[...]")
        selected.append(lines[index])
        previous = index

    # The markers and joins add characters the budget did not account for, and
    # the cap is a real provider limit rather than a preference.
    return "\n".join(selected)[:max_chars]


def _extract_json(raw: str) -> dict:
    text = raw.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()

    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON object in response: {raw[:200]!r}")
    return json.loads(text[start : end + 1])


def summary_path(course_id: int, tenant: str = DEFAULT_TENANT) -> Path:
    """Where one course's facts live.

    The default namespace keeps the original flat layout, so summaries written
    before tenancy existed (including the ones baked into the demo image) are
    still found. Per install summaries go in a subdirectory named for the
    namespace key, which is a hash and therefore already safe as a path segment.
    """
    if tenant == DEFAULT_TENANT:
        return SUMMARY_DIR / f"course_{course_id}.json"
    return SUMMARY_DIR / tenant / f"course_{course_id}.json"


def load_summary(course_id: int, tenant: str = DEFAULT_TENANT) -> CourseSummary | None:
    path = summary_path(course_id, tenant)
    if not path.exists():
        return None
    try:
        return CourseSummary(**json.loads(path.read_text(encoding="utf-8")))
    except (ValidationError, json.JSONDecodeError) as e:
        logger.warning(f"Stored summary for course {course_id} is unreadable: {e}")
        return None


def save_summary(summary: CourseSummary, tenant: str = DEFAULT_TENANT) -> None:
    path = summary_path(summary.course_id, tenant)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(summary.model_dump_json(indent=2), encoding="utf-8")


def _looks_like_a_size_limit(error: Exception) -> bool:
    """Whether a provider rejected the request for being too large.

    Real syllabi run past the per minute token limits of free tiers. Groq answers
    with a 413 and a rate_limit_exceeded code, which is worth distinguishing from
    a genuine failure because a shorter request will succeed.
    """
    message = str(error).lower()
    return "413" in message or "too large" in message or "rate_limit" in message


def extract_summary(course_id: int, course_name: str, syllabus_text: str) -> CourseSummary:
    """Ask the model for the structured facts, retrying once if it does not parse.

    The whole syllabus is sent rather than retrieved chunks, because the point is
    to catch every date, and chunking is exactly what scatters them. It is capped
    at EXTRACTION_MAX_CHARS first, since a real syllabus can exceed the tokens per
    minute a free tier allows, but the cap picks the parts that carry answers
    rather than simply cutting at the limit. See select_segments.
    """
    text = select_segments(syllabus_text, EXTRACTION_MAX_CHARS)
    if len(syllabus_text) > EXTRACTION_MAX_CHARS:
        logger.info(
            f"Syllabus for course {course_id} is {len(syllabus_text)} characters, "
            f"extracting from {len(text)} selected characters"
        )

    provider = get_provider()

    def ask(body: str) -> str:
        return provider.chat(
            [
                {"role": "system", "content": EXTRACTION_PROMPT},
                {"role": "user", "content": f"Syllabus:\n{body}"},
            ],
            temperature=0.0,
        )

    try:
        raw = ask(text)
    except Exception as e:
        if not _looks_like_a_size_limit(e):
            raise
        # Halve the budget and choose again rather than losing the summary
        # entirely. Re-selecting beats cutting the selection in half, which
        # would throw away whichever answers happened to sit at the end.
        text = select_segments(syllabus_text, EXTRACTION_MAX_CHARS // 2)
        logger.info(f"Provider rejected the size, retrying course {course_id} at {len(text)} chars")
        raw = ask(text)

    messages = [
        {"role": "system", "content": EXTRACTION_PROMPT},
        {"role": "user", "content": f"Syllabus:\n{text}"},
    ]

    for attempt in (1, 2):
        try:
            payload = _extract_json(raw)
            return CourseSummary(
                course_id=course_id, course_name=course_name, **payload
            )
        except (ValueError, json.JSONDecodeError, ValidationError) as e:
            if attempt == 2:
                raise
            logger.info(f"Extraction reply did not validate, retrying once: {e}")
            messages.append({"role": "assistant", "content": raw})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"That did not validate: {e}\n"
                        "Reply with only the corrected JSON object."
                    ),
                }
            )
            raw = provider.chat(messages, temperature=0.0)

    raise RuntimeError("unreachable")


def extract_and_save(
    course_id: int,
    course_name: str,
    syllabus_text: str,
    tenant: str = DEFAULT_TENANT,
) -> CourseSummary | None:
    """Extract and persist, swallowing failures.

    Called at the end of ingestion. A model that is slow, unreachable, or simply
    bad at JSON must not stop a student from asking questions.
    """
    try:
        summary = extract_summary(course_id, course_name, syllabus_text)
    except ProviderBusy:
        # Not a failure to extract: nothing was tried. The caller says when to
        # come back.
        raise
    except Exception as e:
        logger.warning(f"Could not extract a summary for course {course_id}: {e}")
        return None

    save_summary(summary, tenant)
    logger.info(
        f"Extracted {len(summary.key_dates)} dates and "
        f"{len(summary.grading)} grade components for course {course_id}"
    )
    return summary
