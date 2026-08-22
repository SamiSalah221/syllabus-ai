from unittest.mock import patch

from src.budget import Budget, estimate_chat_cost, estimate_tokens, next_reset

INSTALL = "9f8a1c2d-3e4b-4f56-9a7b-8c9d0e1f2a3b"


def test_estimate_tokens_never_returns_zero():
    """A zero estimate would let empty-ish requests through the budget for free."""
    assert estimate_tokens("") == 1
    assert estimate_tokens("a") == 1
    assert estimate_tokens("x" * 400) == 100


def test_a_chat_is_estimated_well_above_the_question_alone():
    """Most of a chat turn is the retrieved context, not what the student typed."""
    assert estimate_chat_cost("When is the midterm?") > 1000


def test_chats_are_capped_per_install():
    budget = Budget(global_tokens=10_000_000, install_chats=2)

    assert budget.check_chat(INSTALL, 10) is None
    assert budget.check_chat(INSTALL, 10) is None

    denial = budget.check_chat(INSTALL, 10)
    assert denial is not None
    assert denial.code == "install_quota"


def test_one_install_hitting_its_cap_does_not_block_another():
    budget = Budget(global_tokens=10_000_000, install_chats=1)

    budget.check_chat("install-a", 10)

    assert budget.check_chat("install-a", 10) is not None
    assert budget.check_chat("install-b", 10) is None


def test_the_global_budget_stops_everyone_at_once():
    """This is the limit the provider actually enforces."""
    budget = Budget(global_tokens=100, install_chats=100)

    assert budget.check_chat("install-a", 60) is None

    denial = budget.check_chat("install-b", 60)
    assert denial is not None
    assert denial.code == "global_budget"


def test_the_install_cap_is_checked_before_the_global_one():
    """A student over their own limit should hear that, not that the site is busy."""
    budget = Budget(global_tokens=1, install_chats=0)

    denial = budget.check_chat(INSTALL, 5000)
    assert denial is not None
    assert denial.code == "install_quota"


def test_extractions_have_their_own_cap():
    """Re-reading a syllabus is rarer and far more expensive than a question."""
    budget = Budget(global_tokens=10_000_000, install_chats=100, install_ingests=1)

    assert budget.check_extraction(INSTALL, 4000) is None
    assert budget.check_extraction(INSTALL, 4000) is not None
    # Chatting is unaffected by having used up the extraction allowance.
    assert budget.check_chat(INSTALL, 10) is None


def test_charging_counts_toward_the_global_budget():
    budget = Budget(global_tokens=1000, install_chats=100)

    budget.check_chat(INSTALL, 500)
    budget.charge(400)

    assert budget.snapshot()["tokens_today"] == 900
    assert budget.check_chat(INSTALL, 200) is not None


def test_a_new_day_clears_the_counters():
    budget = Budget(global_tokens=100, install_chats=1)

    with patch("src.budget._today", return_value="2026-08-05"):
        budget.check_chat(INSTALL, 90)
        assert budget.check_chat(INSTALL, 5) is not None

    with patch("src.budget._today", return_value="2026-08-06"):
        assert budget.check_chat(INSTALL, 90) is None
        assert budget.snapshot()["day"] == "2026-08-06"


def test_a_denial_tells_the_client_when_to_come_back():
    budget = Budget(global_tokens=1, install_chats=0)

    denial = budget.check_chat(INSTALL, 10)
    assert denial is not None

    payload = denial.as_response()
    assert payload["code"] == "install_quota"
    assert payload["retry_at"] == next_reset()
    assert payload["detail"]


def test_snapshot_reports_what_is_left_and_who_is_active():
    budget = Budget(global_tokens=1000, install_chats=100)

    budget.check_chat("install-a", 100)
    budget.check_chat("install-b", 100)
    budget.check_extraction("install-b", 100)

    snapshot = budget.snapshot()
    assert snapshot["tokens_today"] == 300
    assert snapshot["tokens_remaining"] == 700
    assert snapshot["chats_today"] == 2
    assert snapshot["extractions_today"] == 1
    assert snapshot["active_installs"] == 2


def test_rejections_are_counted_so_the_limits_can_be_tuned():
    budget = Budget(global_tokens=10_000_000, install_chats=1)

    budget.check_chat(INSTALL, 10)
    budget.check_chat(INSTALL, 10)
    budget.check_chat(INSTALL, 10)

    assert budget.snapshot()["quota_rejections_today"] == 2


def test_a_refund_gives_back_an_estimate_that_was_never_spent():
    """Five days of 500s on a retired model burned the budget for no answers."""
    budget = Budget(global_tokens=10_000)

    assert budget.check_chat(INSTALL, 2_000) is None
    assert budget.snapshot()["tokens_today"] == 2_000

    budget.refund(2_000)
    assert budget.snapshot()["tokens_today"] == 0


def test_a_refund_cannot_take_the_day_below_zero():
    budget = Budget(global_tokens=10_000)
    budget.check_chat(INSTALL, 100)

    budget.refund(9_999)
    assert budget.snapshot()["tokens_today"] == 0


def test_a_refund_does_not_give_back_the_daily_question_count():
    """The count is a loop stopper, not a bill: a failed request still asked."""
    budget = Budget(global_tokens=10_000, install_chats=1)

    assert budget.check_chat(INSTALL, 100) is None
    budget.refund(100)

    denial = budget.check_chat(INSTALL, 100)
    assert denial is not None and denial.code == "install_quota"
