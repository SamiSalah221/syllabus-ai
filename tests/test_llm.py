from unittest.mock import MagicMock, patch

import pytest

from src.llm import (
    OllamaProvider,
    OpenAICompatProvider,
    ProviderBusy,
    ProviderDailyLimit,
    build_provider,
)


def test_build_provider_selects_ollama():
    assert build_provider("ollama").name == "ollama"


@patch("src.llm.OPENAI_COMPAT_API_KEY", "test-key")
def test_build_provider_selects_openai_compat():
    assert build_provider("openai_compat").name == "openai_compat"


def test_build_provider_rejects_unknown_name():
    with pytest.raises(ValueError, match="Unknown LLM_PROVIDER"):
        build_provider("not-a-provider")


def test_openai_compat_requires_an_api_key():
    with pytest.raises(ValueError, match="OPENAI_COMPAT_API_KEY"):
        OpenAICompatProvider(api_key="")


@patch("src.llm.OPENAI_COMPAT_API_KEY", "")
def test_openai_compat_fails_clearly_when_nothing_is_configured():
    """A machine with no .env, such as CI, must get the actionable error.

    Config is read inside __init__ rather than bound as a default argument, so
    this patch takes effect. Binding it as a default made the check depend on
    whatever was set when the module was first imported.
    """
    with pytest.raises(ValueError, match="LLM_PROVIDER=ollama"):
        OpenAICompatProvider()


@patch("src.llm.OPENAI_COMPAT_MODEL", "configured-model")
@patch("src.llm.OPENAI_COMPAT_API_KEY", "configured-key")
def test_openai_compat_reads_config_at_construction_time():
    assert OpenAICompatProvider().model == "configured-model"


@patch("src.llm.LLM_MODEL", "configured-local-model")
def test_ollama_reads_config_at_construction_time():
    assert OllamaProvider().model == "configured-local-model"


def test_ollama_chat_returns_message_content():
    provider = OllamaProvider(model="llama3.2")
    client = MagicMock()
    client.chat.return_value.message.content = "The midterm is March 11."

    with patch.object(provider, "_client", return_value=client):
        assert provider.chat([{"role": "user", "content": "hi"}]) == (
            "The midterm is March 11."
        )

    assert client.chat.call_args.kwargs["model"] == "llama3.2"
    assert client.chat.call_args.kwargs["options"]["temperature"] == 0.1


def test_ollama_stream_yields_non_empty_pieces():
    provider = OllamaProvider()
    client = MagicMock()
    client.chat.return_value = [
        MagicMock(**{"message.content": "Mid"}),
        MagicMock(**{"message.content": ""}),
        MagicMock(**{"message.content": "term"}),
    ]

    with patch.object(provider, "_client", return_value=client):
        assert list(provider.stream([{"role": "user", "content": "hi"}])) == [
            "Mid",
            "term",
        ]

    assert client.chat.call_args.kwargs["stream"] is True


def test_openai_compat_chat_returns_first_choice():
    provider = OpenAICompatProvider(api_key="test-key", model="llama-3.3-70b-versatile")
    client = MagicMock()
    client.chat.completions.create.return_value.choices = [
        MagicMock(**{"message.content": "The final is May 4."})
    ]

    with patch.object(provider, "_client", return_value=client):
        assert provider.chat([{"role": "user", "content": "hi"}]) == "The final is May 4."

    assert client.chat.completions.create.call_args.kwargs["model"] == (
        "llama-3.3-70b-versatile"
    )


def test_openai_compat_stream_skips_empty_and_choiceless_chunks():
    provider = OpenAICompatProvider(api_key="test-key")
    client = MagicMock()
    client.chat.completions.create.return_value = [
        MagicMock(choices=[MagicMock(**{"delta.content": "May"})]),
        MagicMock(choices=[]),  # keepalive chunk, must not crash
        MagicMock(choices=[MagicMock(**{"delta.content": None})]),
        MagicMock(choices=[MagicMock(**{"delta.content": " 4"})]),
    ]

    with patch.object(provider, "_client", return_value=client):
        assert list(provider.stream([{"role": "user", "content": "hi"}])) == ["May", " 4"]

    assert client.chat.completions.create.call_args.kwargs["stream"] is True


class ModelGone(Exception):
    """What an OpenAI compatible client raises for a model that no longer exists."""


def test_a_retired_model_falls_back_to_the_next_one():
    """Groq retired the configured model on 2026-08-16 and every answer became a 500."""
    provider = OpenAICompatProvider(
        api_key="test-key",
        model="llama-3.3-70b-versatile",
        fallbacks=["openai/gpt-oss-120b"],
    )
    client = MagicMock()
    answer = MagicMock()
    answer.choices = [MagicMock(**{"message.content": "The final is May 4."})]

    def create(**kwargs):
        if kwargs["model"] == "llama-3.3-70b-versatile":
            raise ModelGone(
                "Error code: 404 - {'error': {'message': 'The model "
                "`llama-3.3-70b-versatile` does not exist', 'code': 'model_not_found'}}"
            )
        return answer

    client.chat.completions.create.side_effect = create

    with patch.object(provider, "_client", return_value=client):
        assert provider.chat([{"role": "user", "content": "hi"}]) == "The final is May 4."

    # The instance moved on, so the next question does not pay for the failure.
    assert provider.model == "openai/gpt-oss-120b"


def test_a_stream_falls_back_before_any_token_is_yielded():
    provider = OpenAICompatProvider(
        api_key="test-key", model="gone-model", fallbacks=["openai/gpt-oss-20b"]
    )
    client = MagicMock()

    def create(**kwargs):
        if kwargs["model"] == "gone-model":
            raise ModelGone("model_decommissioned")
        return [
            MagicMock(choices=[MagicMock(**{"delta.content": "May "})]),
            MagicMock(choices=[MagicMock(**{"delta.content": "4."})]),
        ]

    client.chat.completions.create.side_effect = create

    with patch.object(provider, "_client", return_value=client):
        assert list(provider.stream([{"role": "user", "content": "hi"}])) == ["May ", "4."]

    assert provider.model == "openai/gpt-oss-20b"


def test_an_error_that_is_not_about_the_model_is_raised_as_is():
    """A bad key or a network failure must not silently try every model in turn."""
    provider = OpenAICompatProvider(
        api_key="test-key", model="openai/gpt-oss-120b", fallbacks=["openai/gpt-oss-20b"]
    )
    client = MagicMock()
    client.chat.completions.create.side_effect = ValueError("Invalid API key")

    with patch.object(provider, "_client", return_value=client):
        with pytest.raises(ValueError, match="Invalid API key"):
            provider.chat([{"role": "user", "content": "hi"}])

    assert client.chat.completions.create.call_count == 1
    assert provider.model == "openai/gpt-oss-120b"


def test_the_last_model_in_the_chain_raises_rather_than_looping():
    provider = OpenAICompatProvider(api_key="test-key", model="only-model", fallbacks=[])
    client = MagicMock()
    client.chat.completions.create.side_effect = ModelGone("model_not_found")

    with patch.object(provider, "_client", return_value=client):
        with pytest.raises(ModelGone):
            provider.chat([{"role": "user", "content": "hi"}])


def test_a_short_rate_limit_is_waited_out_once():
    """The per minute ceiling clears while the student is still looking at the panel."""
    provider = OpenAICompatProvider(
        api_key="test-key", model="openai/gpt-oss-120b", fallbacks=[]
    )
    client = MagicMock()
    answer = MagicMock()
    answer.choices = [MagicMock(**{"message.content": "OK"})]
    client.chat.completions.create.side_effect = [
        Exception("Error code: 429 - rate_limit_exceeded, please try again in 1.5s"),
        answer,
    ]

    with patch.object(provider, "_client", return_value=client):
        with patch("src.llm.time.sleep") as sleep:
            assert provider.chat([{"role": "user", "content": "hi"}]) == "OK"

    sleep.assert_called_once()
    assert sleep.call_args.args[0] == 1.5


def test_a_long_rate_limit_is_not_waited_out():
    """A daily limit does not clear in a request, so it is reported instead."""
    provider = OpenAICompatProvider(api_key="test-key", model="openai/gpt-oss-120b")
    client = MagicMock()
    client.chat.completions.create.side_effect = Exception(
        "Error code: 429 - rate limit reached, please try again in 3600s"
    )

    with patch.object(provider, "_client", return_value=client):
        with pytest.raises(ProviderBusy) as busy:
            provider.chat([{"role": "user", "content": "hi"}])

    assert busy.value.retry_after == 3600
    # Once on each model, and no waiting.
    assert client.chat.completions.create.call_count == 2


def test_the_configured_model_is_checked_against_what_the_provider_serves():
    from src.llm import check_configured_model

    provider = OpenAICompatProvider(
        api_key="test-key", model="llama-3.3-70b-versatile", fallbacks=["openai/gpt-oss-120b"]
    )

    with patch("src.llm.get_provider", return_value=provider):
        with patch.object(provider, "available_models", return_value={"openai/gpt-oss-120b"}):
            problem = check_configured_model()
        assert problem is not None
        assert "llama-3.3-70b-versatile" in problem
        assert "openai/gpt-oss-120b" in problem

        with patch.object(
            provider, "available_models", return_value={"llama-3.3-70b-versatile"}
        ):
            assert check_configured_model() is None

        # A provider that will not answer must not be reported as broken.
        with patch.object(provider, "available_models", return_value=set()):
            assert check_configured_model() is None


def test_a_request_waits_out_a_rate_limit_at_most_once():
    """Sleeping once per candidate model could outlive the client that is waiting."""
    provider = OpenAICompatProvider(
        api_key="test-key", model="first-model", fallbacks=["second-model"]
    )
    client = MagicMock()
    client.chat.completions.create.side_effect = Exception(
        "Error code: 429 - rate_limit_exceeded, please try again in 2s"
    )

    with patch.object(provider, "_client", return_value=client):
        with patch("src.llm.time.sleep") as sleep:
            with pytest.raises(ProviderBusy):
                provider.chat([{"role": "user", "content": "hi"}])

    assert sleep.call_count == 1


LIMIT = (
    "Error code: 429 - {'error': {'message': 'Rate limit reached on tokens per "
    "minute (TPM): Limit 8000. Please try again in 42.5s.', 'code': 'rate_limit_exceeded'}}"
)
DAY_LIMIT = (
    "Error code: 429 - Rate limit reached on tokens per day (TPD): Limit 200000. "
    "Please try again in 7m12.5s."
)


def _limited(behaviour):
    """A provider with two models, and what each one does when asked."""
    provider = OpenAICompatProvider(api_key="test-key", model="big", fallbacks=["small"])
    client = MagicMock()
    ok = MagicMock()
    ok.choices = [MagicMock(**{"message.content": "OK"})]

    def create(**kwargs):
        outcome = behaviour[kwargs["model"]]
        if outcome is None:
            return ok
        raise Exception(outcome)

    client.chat.completions.create.side_effect = create
    return provider, client


def _ask_limited(provider, client):
    with patch.object(provider, "_client", return_value=client):
        with patch("src.llm.time.sleep") as sleep:
            try:
                return provider.chat([{"role": "user", "content": "hi"}])
            finally:
                sleep.assert_not_called()


def test_a_rate_limit_borrows_the_fallback_for_that_request_only():
    provider, client = _limited({"big": LIMIT, "small": None})

    assert _ask_limited(provider, client) == "OK"
    assert provider.model == "big"


def test_every_model_limited_is_busy_with_the_soonest_wait():
    provider, client = _limited({"big": LIMIT, "small": LIMIT.replace("42.5s", "1m2s")})

    with pytest.raises(ProviderBusy) as busy:
        _ask_limited(provider, client)

    assert busy.value.retry_after == 43
    assert not isinstance(busy.value, ProviderDailyLimit)
    assert provider.model == "big"


def test_a_daily_limit_on_every_model_says_so():
    provider, client = _limited({"big": DAY_LIMIT, "small": DAY_LIMIT})

    with pytest.raises(ProviderDailyLimit) as busy:
        _ask_limited(provider, client)

    assert busy.value.retry_after == 433


def test_a_request_too_large_is_not_treated_as_busy():
    too_large = "Error code: 413 - Request too large, rate_limit_exceeded"
    provider, client = _limited({"big": too_large, "small": None})

    with pytest.raises(Exception, match="413"):
        _ask_limited(provider, client)

    assert client.chat.completions.create.call_count == 1


def test_the_sdk_does_not_retry_behind_our_back():
    with patch("openai.OpenAI") as client:
        OpenAICompatProvider(api_key="test-key")._client()

    assert client.call_args.kwargs["max_retries"] == 0


class ServerFault(Exception):
    status_code = 503


def test_a_passing_provider_fault_tries_the_next_model_for_that_request_only():
    """With the SDK's retries off, one dropped connection would fail the question."""
    provider = OpenAICompatProvider(api_key="test-key", model="first", fallbacks=["second"])
    client = MagicMock()
    answer = MagicMock()
    answer.choices = [MagicMock(**{"message.content": "OK"})]
    client.chat.completions.create.side_effect = [ServerFault("unavailable"), answer]

    with patch.object(provider, "_client", return_value=client):
        assert provider.chat([{"role": "user", "content": "hi"}]) == "OK"

    assert provider.model == "first"


def test_a_provider_that_is_down_on_every_model_raises_the_real_error():
    provider = OpenAICompatProvider(api_key="test-key", model="first", fallbacks=["second"])
    client = MagicMock()
    client.chat.completions.create.side_effect = ServerFault("unavailable")

    with patch.object(provider, "_client", return_value=client):
        with pytest.raises(ServerFault):
            provider.chat([{"role": "user", "content": "hi"}])

    assert client.chat.completions.create.call_count == 2
