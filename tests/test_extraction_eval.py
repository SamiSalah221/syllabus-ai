from evals.extraction_eval import names_match, score_dates, score_grading


def test_names_match_tolerates_phrasing():
    """Otherwise the score measures wording rather than extraction."""
    assert names_match("Programming Assignments", "Programming Assignment")
    assert names_match("Midterm", "Midterm Exam")
    assert names_match("Final Exam", "final exam")


def test_names_match_still_separates_different_things():
    assert not names_match("Midterm Exam", "Final Exam")
    assert not names_match("Quizzes", "Participation")


def test_a_grade_component_needs_the_right_weight():
    """A calculator built on a wrong percentage is worse than none."""
    expected = [{"name": "Midterm", "weight_percent": 25}]

    right = score_grading(expected, [{"name": "Midterm Exam", "weight_percent": 25}])
    wrong = score_grading(expected, [{"name": "Midterm Exam", "weight_percent": 30}])

    assert right.recall == 1.0
    assert wrong.recall == 0.0
    assert wrong.misses == ["Midterm at 25 percent"]


def test_precision_notices_invented_components():
    expected = [{"name": "Midterm", "weight_percent": 25}]
    actual = [
        {"name": "Midterm", "weight_percent": 25},
        {"name": "Attendance", "weight_percent": 10},
    ]

    score = score_grading(expected, actual)

    assert score.recall == 1.0
    assert score.precision == 0.5


def test_a_date_needs_the_right_day():
    expected = [{"title": "Midterm Exam", "date": "2026-03-11"}]

    right = score_dates(expected, [{"title": "Midterm", "date": "2026-03-11"}])
    wrong = score_dates(expected, [{"title": "Midterm", "date": "2026-03-18"}])

    assert right.recall == 1.0
    assert wrong.recall == 0.0


def test_nothing_expected_scores_zero_rather_than_dividing_by_zero():
    score = score_grading([], [])

    assert score.recall == 0.0
    assert score.precision == 0.0
