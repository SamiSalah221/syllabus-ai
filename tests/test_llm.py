from unittest.mock import MagicMock, patch

import pytest

from src.llm import OllamaProvider, OpenAICompatProvider, build_provider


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
