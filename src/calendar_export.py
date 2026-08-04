"""Turn extracted dates into a calendar file.

An all day VEVENT per key date. Students import this once and stop missing
deadlines they already had, which is the whole point of the feature.
"""

from datetime import date, timedelta

from icalendar import Calendar, Event

from src.extraction import CourseSummary

# A stable namespace so re-importing an updated file updates the same events
# instead of duplicating them.
UID_DOMAIN = "syllabusai"


def build_calendar(summary: CourseSummary) -> Calendar:
    calendar = Calendar()
    calendar.add("prodid", "-//SyllabusAI//Course deadlines//EN")
    calendar.add("version", "2.0")
    calendar.add("x-wr-calname", summary.course_name or f"Course {summary.course_id}")

    for index, key_date in enumerate(summary.key_dates):
        event = Event()
        event.add("summary", f"{summary.course_name}: {key_date.title}".strip(": "))
        event.add("uid", f"{summary.course_id}-{index}@{UID_DOMAIN}")

        starts = date.fromisoformat(key_date.date)
        event.add("dtstart", starts)
        # An all day event ends on the following day per RFC 5545.
        event.add("dtend", starts + timedelta(days=1))

        description = key_date.detail or ""
        if key_date.kind and key_date.kind != "other":
            description = f"{key_date.kind.capitalize()}. {description}".strip()
        if description:
            event.add("description", description)

        calendar.add_component(event)

    return calendar


def to_ics(summary: CourseSummary) -> bytes:
    return build_calendar(summary).to_ical()
