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
from src.llm import get_provider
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
    at EXTRACTION_MAX_CHARS first: a real syllabus can exceed the tokens per minute
    a free tier allows, and a truncated extraction beats none at all.
    """
    text = syllabus_text[:EXTRACTION_MAX_CHARS]
    if len(syllabus_text) > EXTRACTION_MAX_CHARS:
        logger.info(
            f"Syllabus for course {course_id} is {len(syllabus_text)} characters, "
            f"extracting from the first {EXTRACTION_MAX_CHARS}"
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
        # Halve it and try once more rather than losing the summary entirely.
        text = text[: len(text) // 2]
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
    except Exception as e:
        logger.warning(f"Could not extract a summary for course {course_id}: {e}")
        return None

    save_summary(summary, tenant)
    logger.info(
        f"Extracted {len(summary.key_dates)} dates and "
        f"{len(summary.grading)} grade components for course {course_id}"
    )
    return summary
