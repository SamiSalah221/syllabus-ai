"""Reconciling dates Canvas knows with dates a model read out of prose.

Two sources disagree about when things are due. Canvas holds a real timestamp on
every assignment, which is exact. The model reads sentences like "the midterm is
the Wednesday before spring break" and produces a guess, which is useful when
there is nothing better and wrong often enough to matter.

So Canvas wins wherever it has an opinion, and extraction fills the gaps: exams
mentioned only in prose, holidays, the last day to withdraw. Grading weights and
policies stay entirely with extraction, since Canvas has no idea about those.
"""

import logging
import re
from datetime import date, datetime

logger = logging.getLogger(__name__)

# Words in an assignment title that say what kind of thing it is. Ordered, so
# "final exam" is an exam rather than an assignment.
KIND_HINTS = [
    ("exam", ("exam", "midterm", "final")),
    ("assignment", ("quiz", "homework", "assignment", "project", "lab", "essay")),
]

_PUNCTUATION = re.compile(r"[^a-z0-9]+")


def _normalize(title: str) -> str:
    """Reduce a title to something two sources can be compared on."""
    return _PUNCTUATION.sub(" ", title.lower()).strip()


def kind_for(title: str) -> str:
    lowered = title.lower()
    for kind, words in KIND_HINTS:
        if any(word in lowered for word in words):
            return kind
    return "deadline"


def parse_due(value: str | None) -> str | None:
    """Pull an ISO date out of whatever Canvas gave us, or give up.

    Canvas returns ISO 8601 timestamps from the API and human strings like
    "Mar 11 by 11:59pm" from the page. Only the first is trustworthy enough to
    put in a calendar, so anything that does not parse cleanly is dropped
    rather than guessed at: a date in the wrong year is worse than no date.
    """
    if not value:
        return None

    text = value.strip()
    if not text:
        return None

    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.date().isoformat()
    except ValueError:
        pass

    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


_LOCAL_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_CLOCK = re.compile(r"\d{1,2}[:.]\d{2}(?: ?[AaPp]\.?[Mm]\.?)?")


def local_day(item: dict) -> date | None:
    """The day a row is due where the student is, as their browser worked it out.

    `due_at` is a UTC instant: 11:59 PM on August 21 in Arizona arrives as
    06:59 on August 22. The server cannot know the student's zone, so the
    browser sends the local day as `due_on` and that wins when it is usable.
    """
    value = item.get("due_on")
    if not isinstance(value, str) or not _LOCAL_DAY.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def due_phrase(item: dict) -> str | None:
    """"Monday, August 21, 2023 at 11:59 PM", or None without a usable local day."""
    day = local_day(item)
    if day is None:
        return None

    phrase = f"{day:%A, %B} {day.day}, {day.year}"
    clock = item.get("due_time")
    if isinstance(clock, str):
        # Browsers format times with narrow and non breaking spaces.
        clock = " ".join(clock.split())
        if _CLOCK.fullmatch(clock):
            phrase = f"{phrase} at {clock}"
    return phrase


def dates_from_assignments(assignments: list[dict]) -> list[dict]:
    """Turn scraped assignment rows into key dates."""
    dates = []
    for item in assignments or []:
        name = (item.get("name") or "").strip()
        day = local_day(item)
        due = day.isoformat() if day else parse_due(item.get("due_at"))
        if not name or not due:
            continue

        detail = None
        points = item.get("points_possible")
        if points:
            detail = f"{points} points"

        dates.append(
            {"title": name, "date": due, "kind": kind_for(name), "detail": detail}
        )

    return dates


def merge_key_dates(scraped: list[dict], extracted: list[dict]) -> list[dict]:
    """Combine both sources, letting Canvas override the model.

    A model entry is dropped when Canvas already has one for the same thing,
    matched on normalized title or on the pairing of a date with an overlapping
    title. Everything else survives, because a syllabus mentions plenty that is
    not an assignment record.
    """
    merged = list(scraped)
    seen_titles = {_normalize(d["title"]) for d in scraped}
    seen_dates = {d["date"] for d in scraped}

    for entry in extracted or []:
        title = _normalize(entry.get("title", ""))
        if not title:
            continue

        if title in seen_titles:
            continue

        # Same day and a shared significant word is almost always the same event
        # described twice, for example "Midterm Exam" against "Midterm 1".
        if entry.get("date") in seen_dates and _overlaps(title, seen_titles):
            continue

        merged.append(entry)
        seen_titles.add(title)

    merged.sort(key=lambda d: (d.get("date") or "", d.get("title") or ""))
    return merged


def _overlaps(title: str, others: set[str]) -> bool:
    words = {w for w in title.split() if len(w) > 3}
    if not words:
        return False
    return any(words & {w for w in other.split() if len(w) > 3} for other in others)
