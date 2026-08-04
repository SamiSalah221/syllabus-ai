import pytest

from src.grades import (
    ScoredComponent,
    current_grade,
    needed_score,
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
