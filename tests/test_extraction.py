import json
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from src.extraction import (
    CourseSummary,
    GradeComponent,
    KeyDate,
    extract_and_save,
    extract_summary,
    load_summary,
    save_summary,
)

VALID_PAYLOAD = {
    "key_dates": [
        {
            "title": "Midterm Exam",
            "date": "2026-03-11",
            "kind": "exam",
            "detail": "during class time",
        }
    ],
    "grading": [
        {"name": "Midterm Exam", "weight_percent": 25},
        {"name": "Final Exam", "weight_percent": 30},
    ],
    "late_policy": "Ten percent per day, up to three days.",
    "office_hours": "Tuesdays 2 to 4 PM",
    "contact": "arivera@example.edu",
}


def _provider_saying(*replies):
    provider = MagicMock()
    provider.chat.side_effect = list(replies)
    return provider


def test_key_date_rejects_a_date_that_is_not_iso():
    # A garbled date silently produces a calendar entry in the wrong year.
    with pytest.raises(ValidationError):
        KeyDate(title="Midterm", date="March 11, 2026")


def test_key_date_rejects_an_impossible_date():
    with pytest.raises(ValidationError):
        KeyDate(title="Midterm", date="2026-02-31")


def test_grade_component_rejects_an_out_of_range_weight():
    with pytest.raises(ValidationError):
        GradeComponent(name="Final", weight_percent=140)


def test_grading_total_adds_up_the_weights():
    summary = CourseSummary(course_id=1, **VALID_PAYLOAD)
    assert summary.grading_total == 55


@patch("src.extraction.get_provider")
def test_extract_summary_parses_a_clean_reply(mock_get_provider):
    mock_get_provider.return_value = _provider_saying(json.dumps(VALID_PAYLOAD))

    summary = extract_summary(1, "CSE 310", "syllabus text")

    assert summary.course_id == 1
    assert summary.course_name == "CSE 310"
    assert summary.key_dates[0].date == "2026-03-11"
    assert summary.key_dates[0].kind == "exam"
    assert summary.grading[1].weight_percent == 30


@patch("src.extraction.get_provider")
def test_extract_summary_handles_a_fenced_reply(mock_get_provider):
    fenced = f"Here you go:\n```json\n{json.dumps(VALID_PAYLOAD)}\n```"
    mock_get_provider.return_value = _provider_saying(fenced)

    assert len(extract_summary(1, "CSE 310", "text").key_dates) == 1


@patch("src.extraction.get_provider")
def test_extract_summary_retries_once_on_a_malformed_reply(mock_get_provider):
    provider = _provider_saying("not json at all", json.dumps(VALID_PAYLOAD))
    mock_get_provider.return_value = provider

    summary = extract_summary(1, "CSE 310", "text")

    assert summary.key_dates[0].title == "Midterm Exam"
    assert provider.chat.call_count == 2
    # The retry must tell the model what was wrong with the first attempt.
    retry_messages = provider.chat.call_args_list[1].args[0]
    assert "did not validate" in retry_messages[-1]["content"]


@patch("src.extraction.get_provider")
def test_extract_summary_retries_on_a_validation_failure_too(mock_get_provider):
    bad = json.dumps({"key_dates": [{"title": "Midterm", "date": "March 11"}]})
    provider = _provider_saying(bad, json.dumps(VALID_PAYLOAD))
    mock_get_provider.return_value = provider

    assert extract_summary(1, "CSE 310", "text").key_dates[0].date == "2026-03-11"
    assert provider.chat.call_count == 2


@patch("src.extraction.get_provider")
def test_extract_summary_gives_up_after_the_second_failure(mock_get_provider):
    mock_get_provider.return_value = _provider_saying("nope", "still nope")

    with pytest.raises((ValueError, ValidationError)):
        extract_summary(1, "CSE 310", "text")


@patch("src.extraction.get_provider")
def test_long_syllabus_is_truncated_before_sending(mock_get_provider):
    """Real syllabi run past the tokens per minute a free tier allows. A truncated
    extraction beats the 413 that a full one produced."""
    from src.config import EXTRACTION_MAX_CHARS

    provider = _provider_saying(json.dumps(VALID_PAYLOAD))
    mock_get_provider.return_value = provider

    extract_summary(1, "CSE 310", "x" * (EXTRACTION_MAX_CHARS * 3))

    sent = provider.chat.call_args.args[0][-1]["content"]
    assert len(sent) <= EXTRACTION_MAX_CHARS + 200  # plus the prompt wrapper


@patch("src.extraction.get_provider")
def test_a_size_rejection_is_retried_smaller(mock_get_provider):
    provider = MagicMock()
    provider.chat.side_effect = [
        Exception("Error code: 413 - Request too large ... rate_limit_exceeded"),
        json.dumps(VALID_PAYLOAD),
    ]
    mock_get_provider.return_value = provider

    summary = extract_summary(1, "CSE 310", "y" * 20000)

    assert summary.key_dates[0].title == "Midterm Exam"
    first = len(provider.chat.call_args_list[0].args[0][-1]["content"])
    second = len(provider.chat.call_args_list[1].args[0][-1]["content"])
    assert second < first, "the retry has to be smaller or it fails the same way"


@patch("src.extraction.get_provider")
def test_a_failure_that_is_not_about_size_is_not_retried_smaller(mock_get_provider):
    provider = MagicMock()
    provider.chat.side_effect = Exception("Connection refused")
    mock_get_provider.return_value = provider

    with pytest.raises(Exception, match="Connection refused"):
        extract_summary(1, "CSE 310", "text")

    # Shrinking the input would not fix a network error.
    assert provider.chat.call_count == 1


@patch("src.extraction.get_provider")
def test_extract_and_save_swallows_failures(mock_get_provider):
    """Ingestion must survive a model that cannot produce JSON, because
    answering questions matters more than the extras."""
    mock_get_provider.side_effect = RuntimeError("provider is down")

    assert extract_and_save(1, "CSE 310", "text") is None


def test_summary_round_trips_through_disk(tmp_path):
    summary = CourseSummary(course_id=4242, course_name="CSE 310", **VALID_PAYLOAD)

    with patch("src.extraction.SUMMARY_DIR", tmp_path):
        save_summary(summary)
        loaded = load_summary(4242)

    assert loaded is not None
    assert loaded.course_name == "CSE 310"
    assert loaded.key_dates[0].date == "2026-03-11"
    assert loaded.grading_total == 55


def test_load_summary_returns_none_when_absent(tmp_path):
    with patch("src.extraction.SUMMARY_DIR", tmp_path):
        assert load_summary(999) is None


def test_load_summary_survives_a_corrupt_file(tmp_path):
    (tmp_path / "course_5.json").write_text("{not json", encoding="utf-8")

    with patch("src.extraction.SUMMARY_DIR", tmp_path):
        assert load_summary(5) is None
