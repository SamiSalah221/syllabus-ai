from src.merge import (
    dates_from_assignments,
    kind_for,
    merge_key_dates,
    parse_due,
)


def test_parse_due_reads_a_canvas_timestamp():
    assert parse_due("2026-03-11T06:59:00Z") == "2026-03-11"
    assert parse_due("2026-04-15T23:59:00-07:00") == "2026-04-15"
    assert parse_due("2026-04-15") == "2026-04-15"


def test_parse_due_refuses_to_guess():
    """A date in the wrong year is worse than no date, so a human string that
    does not parse is dropped rather than interpreted."""
    assert parse_due("Mar 11 by 11:59pm") is None
    assert parse_due("") is None
    assert parse_due(None) is None
    assert parse_due("sometime next week") is None


def test_kind_is_read_from_the_title():
    assert kind_for("Midterm Exam") == "exam"
    assert kind_for("Final Exam") == "exam"
    assert kind_for("Quiz 3") == "assignment"
    assert kind_for("Programming Project 2") == "assignment"
    assert kind_for("Course withdrawal") == "deadline"


def test_assignments_become_dates_with_their_points():
    dates = dates_from_assignments(
        [
            {"name": "Project 2", "due_at": "2026-04-15T23:59:00Z", "points_possible": 100},
            {"name": "Quiz 1", "due_at": "2026-02-03T23:59:00Z"},
        ]
    )

    assert [d["title"] for d in dates] == ["Project 2", "Quiz 1"]
    assert dates[0]["date"] == "2026-04-15"
    assert dates[0]["detail"] == "100 points"
    assert dates[1]["detail"] is None


def test_assignments_without_a_real_date_are_skipped():
    dates = dates_from_assignments(
        [
            {"name": "Ungraded reading", "due_at": None},
            {"name": "", "due_at": "2026-04-15T23:59:00Z"},
            {"name": "Late policy discussion", "due_at": "whenever"},
        ]
    )

    assert dates == []


def test_canvas_wins_when_both_sources_know_about_the_same_thing():
    """Canvas holds the real timestamp. The model read a sentence."""
    scraped = [{"title": "Midterm Exam", "date": "2026-03-11", "kind": "exam", "detail": None}]
    extracted = [{"title": "midterm exam", "date": "2026-03-18", "kind": "exam", "detail": None}]

    merged = merge_key_dates(scraped, extracted)

    assert len(merged) == 1
    assert merged[0]["date"] == "2026-03-11"


def test_extraction_still_supplies_what_canvas_does_not_know():
    """Holidays and withdrawal deadlines are not assignments."""
    scraped = [{"title": "Project 2", "date": "2026-04-15", "kind": "assignment", "detail": None}]
    extracted = [
        {"title": "Spring Break", "date": "2026-03-08", "kind": "holiday", "detail": None},
        {"title": "Last day to withdraw", "date": "2026-03-27", "kind": "other", "detail": None},
    ]

    merged = merge_key_dates(scraped, extracted)

    assert [d["title"] for d in merged] == [
        "Spring Break",
        "Last day to withdraw",
        "Project 2",
    ]


def test_the_same_event_named_differently_on_the_same_day_is_not_duplicated():
    scraped = [{"title": "Midterm Exam", "date": "2026-03-11", "kind": "exam", "detail": None}]
    extracted = [{"title": "Midterm 1", "date": "2026-03-11", "kind": "exam", "detail": None}]

    assert len(merge_key_dates(scraped, extracted)) == 1


def test_a_different_event_on_the_same_day_survives():
    scraped = [{"title": "Project 2", "date": "2026-04-15", "kind": "assignment", "detail": None}]
    extracted = [{"title": "Career fair", "date": "2026-04-15", "kind": "other", "detail": None}]

    assert len(merge_key_dates(scraped, extracted)) == 2


def test_merged_dates_come_back_in_order():
    scraped = [
        {"title": "Final", "date": "2026-05-06", "kind": "exam", "detail": None},
        {"title": "Quiz 1", "date": "2026-02-03", "kind": "assignment", "detail": None},
    ]

    merged = merge_key_dates(scraped, [])

    assert [d["date"] for d in merged] == ["2026-02-03", "2026-05-06"]


def test_no_assignments_leaves_extraction_alone():
    extracted = [{"title": "Midterm", "date": "2026-03-11", "kind": "exam", "detail": None}]

    assert merge_key_dates([], extracted) == extracted
