import pytest

from src.grades import (
    ScoredComponent,
    current_grade,
    drop_lowest,
    needed_score,
    normalize,
    points_locked_in,
    remaining_weight,
    summarize,
)


def _typical_course():
    """Halfway through a course: assignments and midterm graded, final ahead."""
    return [
        ScoredComponent("Assignments", 30, 92.0),
        ScoredComponent("Midterm", 25, 78.0),
        ScoredComponent("Final", 30),
        ScoredComponent("Quizzes", 15),
    ]


def test_current_grade_averages_only_graded_work():
    # (92*30 + 78*25) / 55
    assert current_grade(_typical_course()) == 85.64


def test_current_grade_is_none_before_anything_is_graded():
    assert current_grade([ScoredComponent("Final", 100)]) is None


def test_points_locked_in_is_share_of_the_whole_grade():
    # 92% of 30 points is 27.6, plus 78% of 25 points is 19.5
    assert points_locked_in(_typical_course()) == pytest.approx(47.1)


def test_remaining_weight_counts_ungraded_components():
    assert remaining_weight(_typical_course()) == 45


def test_needed_score_for_a_reachable_target():
    # 90 target less 47.1 already locked in, spread over the remaining 45 percent
    assert needed_score(_typical_course(), 90) == pytest.approx(95.33, abs=0.01)


def test_needed_score_can_exceed_100_when_a_target_is_gone():
    components = [ScoredComponent("Midterm", 60, 40.0), ScoredComponent("Final", 40)]
    # Not clamped on purpose: the honest answer is that this is unreachable.
    assert needed_score(components, 90) > 100


def test_needed_score_can_be_negative_when_already_secured():
    components = [ScoredComponent("Midterm", 80, 100.0), ScoredComponent("Final", 20)]
    assert needed_score(components, 70) < 0


def test_needed_score_is_none_when_everything_is_graded():
    components = [ScoredComponent("Midterm", 50, 80.0), ScoredComponent("Final", 50, 90.0)]
    assert needed_score(components, 90) is None


def test_summarize_explains_a_reachable_target():
    result = summarize(_typical_course(), 90)
    assert "you need" in result["verdict"].lower()
    assert result["current_grade"] == 85.64
    assert result["remaining_weight"] == 45


def test_summarize_explains_an_unreachable_target():
    components = [ScoredComponent("Midterm", 60, 40.0), ScoredComponent("Final", 40)]
    assert "not reachable" in summarize(components, 90)["verdict"].lower()


def test_summarize_explains_an_already_secured_target():
    components = [ScoredComponent("Midterm", 80, 100.0), ScoredComponent("Final", 20)]
    assert "already secured" in summarize(components, 70)["verdict"].lower()


def test_summarize_handles_a_finished_course():
    components = [ScoredComponent("Midterm", 50, 80.0), ScoredComponent("Final", 50, 90.0)]
    result = summarize(components, 90)
    assert result["needed_score"] is None
    assert "final result" in result["verdict"].lower()


def test_placeholder_categories_are_not_part_of_the_grade():
    """CSE 330 had five empty 20 percent categories, so Canvas reported 231.8."""
    components = [
        ScoredComponent("Project 1", 5, 100, assignment_count=1),
        ScoredComponent("Project 2", 10, 80, assignment_count=1),
        ScoredComponent("Midterm", 24.75, 47.6, assignment_count=1),
        ScoredComponent("Final", 24.3, 85.2, assignment_count=1),
        ScoredComponent("SCAI Lessons", 20, None, assignment_count=0),
        ScoredComponent("Advising", 20, None, assignment_count=0),
        ScoredComponent("Career Plan", 20, None, assignment_count=0),
        ScoredComponent("Finances", 20, None, assignment_count=0),
        ScoredComponent("Academic Advising", 20, None, assignment_count=0),
    ]

    scaled = normalize(components)

    assert len(scaled) == 4
    assert abs(sum(c.weight_percent for c in scaled) - 100) < 1e-9

    # Everything real is graded, so nothing is left to play for. The version
    # without normalize said 124.8 percent was.
    assert remaining_weight(scaled) == 0
    assert needed_score(scaled, 90) is None

    expected = (100 * 5 + 80 * 10 + 47.6 * 24.75 + 85.2 * 24.3) / 64.05
    assert abs(current_grade(scaled) - expected) < 0.01
    assert abs(points_locked_in(scaled) - expected) < 0.01


def test_weights_that_already_add_to_100_are_untouched():
    components = [
        ScoredComponent("Exams", 60, 88, assignment_count=2),
        ScoredComponent("Homework", 40, None, assignment_count=3),
    ]

    scaled = normalize(components)

    assert [c.weight_percent for c in scaled] == [60, 40]


def test_a_course_with_no_weights_normalizes_to_nothing_rather_than_dividing_by_zero():
    assert normalize([ScoredComponent("Everything", 0, 90)]) == []


def test_a_course_of_only_placeholders_still_reports_something():
    """Better to scale the empty categories than to show a student nothing."""
    scaled = normalize(
        [
            ScoredComponent("Not started", 30, None, assignment_count=0),
            ScoredComponent("Also not started", 10, None, assignment_count=0),
        ]
    )

    assert [round(c.weight_percent, 4) for c in scaled] == [75.0, 25.0]


def test_the_lowest_score_is_dropped_when_the_instructor_said_so():
    scores = [("a", 10, 10), ("b", 2, 10), ("c", 8, 10)]

    kept = drop_lowest(scores, 1)

    assert sorted(s[0] for s in kept) == ["a", "c"]


def test_a_protected_assignment_is_never_the_one_dropped():
    scores = [("a", 1, 10), ("b", 10, 10), ("c", 5, 10)]

    kept = drop_lowest(scores, 1, never_drop={"a"})

    assert sorted(s[0] for s in kept) == ["a", "b"]


def test_dropping_more_than_exists_leaves_nothing_rather_than_raising():
    assert drop_lowest([("a", 1, 10)], 5) == []
