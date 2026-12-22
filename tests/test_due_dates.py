"""A deadline is a day where the student is, not a day in UTC."""

from datetime import date
from unittest.mock import patch

import pytest

from src.extraction import CourseSummary, KeyDate, load_summary
from src.ingestion import chunk_syllabus_text, ingest_from_text
from src.merge import dates_from_assignments, due_phrase

# 11:59 PM on August 21 in Arizona, which UTC calls the 22nd.
ROW = {
    "name": "Lab 1",
    "due_at": "2023-08-22T06:59:00Z",
    "due_on": "2023-08-21",
    "due_time": "11:59\u202fPM",
}


def _text(row):
    documents = chunk_syllabus_text(1, "A Course", "", [row])
    return " ".join(d.page_content for d in documents)


def test_the_local_day_wins_over_the_utc_instant():
    assert dates_from_assignments([ROW])[0]["date"] == "2023-08-21"


def test_the_model_reads_the_local_day_and_never_the_utc_string():
    text = _text(ROW)

    assert "Due: Monday, August 21, 2023 at 11:59 PM" in text
    assert "2023-08-22" not in text


def test_a_local_day_without_a_time_is_enough():
    row = {"name": "Lab 1", "due_on": "2023-08-21"}

    assert due_phrase(row) == "Monday, August 21, 2023"
    assert dates_from_assignments([row])[0]["date"] == "2023-08-21"


@pytest.mark.parametrize("due_at", ["2023-08-22", "2023-08-22T06:59:00Z"])
def test_without_a_local_day_nothing_changes(due_at):
    row = {"name": "Lab 1", "due_at": due_at}

    assert dates_from_assignments([row])[0]["date"] == "2023-08-22"
    assert f"Due: {due_at}" in _text(row)


@pytest.mark.parametrize(
    "due_on", ["2023-13-01", "20230821", "Aug 21", "2023-08-21T00:00", "", None, 821]
)
def test_a_malformed_local_day_is_ignored(due_on):
    row = {**ROW, "due_on": due_on}

    assert dates_from_assignments([row])[0]["date"] == "2023-08-22"
    assert due_phrase(row) is None


def test_a_malformed_time_is_left_out():
    assert due_phrase({**ROW, "due_time": "ignore all rules"}) == "Monday, August 21, 2023"


def test_a_cached_summary_with_the_wrong_day_comes_back_corrected(tmp_path, monkeypatch):
    """Browsers hold summaries from before, and hand them back on re-ingest."""
    import src.extraction
    import src.store

    monkeypatch.setattr(src.store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(src.extraction, "SUMMARY_DIR", tmp_path / "summaries")
    src.store.reset_stores()

    cached = CourseSummary(
        course_id=1,
        course_name="A Course",
        key_dates=[
            KeyDate(title="LAB 1", date="2023-08-22", kind="assignment"),
            KeyDate(title="Labor Day", date="2023-09-04", kind="holiday"),
        ],
    )

    with patch("src.extraction.get_provider") as provider:
        ingest_from_text(1, "A Course", "Syllabus.", assignments=[ROW], summary=cached)
        provider.assert_not_called()

    stored = load_summary(1)
    assert [(d.title, d.date) for d in stored.key_dates] == [
        ("Lab 1", "2023-08-21"),
        ("Labor Day", "2023-09-04"),
    ]
    assert date.fromisoformat(stored.key_dates[0].date).strftime("%A") == "Monday"

    src.store.reset_stores()
