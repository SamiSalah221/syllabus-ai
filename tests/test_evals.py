"""Tests for the evaluation harness.

The harness is what every retrieval claim will rest on, so its scoring and its
self validation are tested directly.
"""

from evals.dataset import GoldenQuestion, load_validated, normalize, validate
from evals.metrics import RetrievalScores, first_hit_rank, reciprocal_rank


def _question(**overrides) -> GoldenQuestion:
    defaults = {
        "id": "q001",
        "course_file": "a.txt",
        "category": "policy",
        "question": "What is the late policy?",
        "expected_answer": "Ten percent per day.",
        "evidence": "lose 10 percent per day",
    }
    defaults.update(overrides)
    return GoldenQuestion(**defaults)


def test_normalize_collapses_whitespace_and_case():
    assert normalize("Late  work\nloses   10 percent") == "late work loses 10 percent"


def test_first_hit_rank_finds_evidence_across_line_wrapping():
    chunks = [
        "Grading Breakdown\nFinal Exam: 30 percent",
        "Late Work Policy\n\nLate programming assignments\nlose 10 percent per day.",
    ]
    # The evidence spans a line break in the source, which must not cause a miss.
    assert first_hit_rank(chunks, "assignments lose 10 percent per day") == 2


def test_first_hit_rank_is_case_insensitive():
    assert first_hit_rank(["THE MIDTERM IS MARCH 11"], "the midterm is march 11") == 1


def test_first_hit_rank_returns_none_when_absent():
    assert first_hit_rank(["nothing relevant here"], "the midterm is March 11") is None


def test_reciprocal_rank_values():
    assert reciprocal_rank(1) == 1.0
    assert reciprocal_rank(2) == 0.5
    assert reciprocal_rank(None) == 0.0


def test_retrieval_scores_counts_each_cutoff():
    scores = RetrievalScores()
    for rank in (1, 2, 4, None):
        scores.add(rank)

    result = scores.as_dict()
    assert result["questions"] == 4
    assert result["hit@1"] == 0.25  # only the rank 1 question
    assert result["hit@3"] == 0.5  # ranks 1 and 2
    assert result["hit@5"] == 0.75  # ranks 1, 2 and 4
    # (1/1 + 1/2 + 1/4 + 0) / 4
    assert result["mrr"] == 0.4375


def test_retrieval_scores_empty_is_zero_not_a_crash():
    assert RetrievalScores().as_dict()["mrr"] == 0.0


def test_validate_accepts_a_sound_dataset():
    corpus = {"a.txt": "Late programming assignments lose 10 percent per day."}
    assert validate(corpus, [_question()]) == []


def test_validate_rejects_evidence_that_is_not_in_the_syllabus():
    corpus = {"a.txt": "This syllabus says nothing about late work."}
    problems = validate(corpus, [_question()])
    assert len(problems) == 1
    assert "evidence not found verbatim" in problems[0]


def test_validate_rejects_unknown_course_file():
    problems = validate({"b.txt": "text"}, [_question()])
    assert "is not in the corpus" in problems[0]


def test_validate_rejects_duplicate_ids():
    corpus = {"a.txt": "Late programming assignments lose 10 percent per day."}
    problems = validate(corpus, [_question(), _question()])
    assert any("duplicate question id" in p for p in problems)


def test_validate_requires_unanswerable_questions_to_have_no_evidence():
    corpus = {"a.txt": "anything"}
    problems = validate(
        corpus, [_question(category="unanswerable", evidence="something")]
    )
    assert any("must have null evidence" in p for p in problems)


def test_validate_requires_answerable_questions_to_have_evidence():
    corpus = {"a.txt": "anything"}
    problems = validate(corpus, [_question(evidence=None)])
    assert any("missing evidence" in p for p in problems)


def test_the_real_golden_dataset_is_sound():
    """Guards the committed dataset, so a bad edit fails CI instead of silently
    depressing every future score."""
    corpus, questions = load_validated()
    assert len(corpus) >= 5
    assert len(questions) >= 50
    assert any(q.category == "unanswerable" for q in questions)
