"""Choosing what to send when a syllabus is longer than the token budget.

The failure this exists to prevent is specific and was seen on real courses:
grading tables usually sit well into the document, so cutting at a fixed number
of characters reliably produced zero grade components.
"""

from src.extraction import HEAD_CHARS, select_segments

FILLER = "This paragraph describes course philosophy at length and says nothing useful."


def _long_syllabus(grading_at_the_end: bool = True) -> str:
    """A syllabus whose grading table sits far past any naive cutoff."""
    head = [
        "CSE 999 Advanced Things",
        "Instructor: Dr. Example, example@asu.edu",
        "Office hours: Tuesdays 2pm",
        "",
    ]
    body = [FILLER] * 400
    tail = [
        "",
        "Grading Breakdown",
        "Homework: 25%",
        "Midterm Exam: 30%",
        "Final Exam: 35%",
        "Participation: 10%",
        "",
        "Late work loses 10 percent per day.",
    ]
    lines = head + body + (tail if grading_at_the_end else [])
    return "\n".join(lines)


def test_short_syllabi_are_passed_through_untouched():
    text = "CSE 101\nMidterm: 30%\n"
    assert select_segments(text, 16000) == text


def test_the_grading_table_survives_even_when_it_is_at_the_very_end():
    text = _long_syllabus()
    assert len(text) > 16000

    selected = select_segments(text, 16000)

    assert len(selected) <= 16000
    for row in ("Homework: 25%", "Midterm Exam: 30%", "Final Exam: 35%", "Participation: 10%"):
        assert row in selected


def test_naive_truncation_would_have_missed_it():
    """The whole point, stated as a test so the regression is obvious."""
    text = _long_syllabus()

    assert "Homework: 25%" not in text[:16000]
    assert "Homework: 25%" in select_segments(text, 16000)


def test_the_head_is_kept_so_contact_details_are_not_lost():
    selected = select_segments(_long_syllabus(), 16000)

    assert "Instructor: Dr. Example, example@asu.edu" in selected
    assert "Office hours: Tuesdays 2pm" in selected


def test_padding_is_dropped_to_make_room():
    selected = select_segments(_long_syllabus(), 16000)

    # Some filler rides along as context, but not four hundred lines of it.
    assert selected.count(FILLER) < 100


def test_gaps_are_marked_so_the_model_is_not_misled():
    """Without a marker the model sees unrelated lines as consecutive prose."""
    selected = select_segments(_long_syllabus(), 16000)

    assert "[...]" in selected


def test_dates_are_kept_as_well_as_weights():
    lines = ["CSE 101", ""] + [FILLER] * 400 + ["The final exam is on May 4, 2026."]
    text = "\n".join(lines)

    assert "May 4, 2026" in select_segments(text, 16000)


def test_a_tiny_budget_still_returns_the_head():
    selected = select_segments(_long_syllabus(), HEAD_CHARS)

    assert "CSE 999 Advanced Things" in selected
    assert len(selected) <= HEAD_CHARS


def test_a_syllabus_with_no_line_breaks_still_returns_something():
    """A wall of text has no line to select, and returning nothing would mean
    extraction silently saw an empty document."""
    text = "y" * 20000

    selected = select_segments(text, 16000)

    assert len(selected) == 16000


def test_a_tail_with_nothing_interesting_falls_back_to_plain_truncation():
    text = "CSE 101\n" + "\n".join([FILLER] * 400)

    selected = select_segments(text, 16000)

    assert len(selected) == 16000
    assert selected.startswith("CSE 101")


def test_selection_keeps_document_order():
    lines = ["CSE 101", "Homework: 25%"] + [FILLER] * 400 + ["Final Exam: 75%"]
    selected = select_segments("\n".join(lines), 16000)

    assert selected.index("Homework: 25%") < selected.index("Final Exam: 75%")
