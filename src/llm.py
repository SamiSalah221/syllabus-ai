"""Pluggable LLM providers.

Ollama is the default so the project runs locally with no API keys and no data
leaving the machine. Any OpenAI-compatible endpoint (Groq, Gemini, OpenAI) can be
swapped in through configuration, which is what the hosted demo uses and what
keeps the project usable when a local model is unavailable.

Providers expose the same two calls, `chat` and `stream`, so callers never branch
on which one is configured.
"""

import logging
import re
import time
from collections.abc import Callable, Iterator
from functools import lru_cache
from typing import Any, Protocol

from src.config import (
    LLM_MODEL,
    LLM_PROVIDER,
    LLM_TEMPERATURE,
    OLLAMA_BASE_URL,
    OPENAI_COMPAT_API_KEY,
    OPENAI_COMPAT_BASE_URL,
    OPENAI_COMPAT_MODEL,
    OPENAI_COMPAT_MODEL_FALLBACKS,
)

logger = logging.getLogger(__name__)

Message = dict[str, str]

# What a provider says when a model has been retired. Groq removed
# llama-3.3-70b-versatile and llama-3.1-8b-instant on 2026-08-16 and the hosted
# deployment answered every question with a 500 for five days, because the model
# name lived in a default and nothing checked it. Matching on the message text is
# ugly and it is what these APIs give us: the status is a plain 404 or 400.
_MODEL_GONE = re.compile(
    r"model_not_found|model_decommissioned|decommissioned|does not exist|"
    r"has been deprecated|no longer supported",
    re.IGNORECASE,
)

# A per minute limit, unlike a daily one, clears while the student is still
# looking at the panel. Waiting a couple of seconds beats telling them to come
# back tomorrow, so a short retry-after is honoured once.
MAX_RETRY_WAIT_SECONDS = 10.0


def _is_model_gone(err: Exception) -> bool:
    return bool(_MODEL_GONE.search(str(err)))


def _retry_after_seconds(err: Exception) -> float | None:
    """How long a rate limited provider asked us to wait, when that is short."""
    text = str(err)
    if "429" not in text and "rate_limit" not in text.lower():
        return None

    wait: float | None = None
    headers = getattr(getattr(err, "response", None), "headers", None)
    if headers is not None:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw:
            try:
                wait = float(raw)
            except (TypeError, ValueError):
                wait = None

    if wait is None:
        match = re.search(r"try again in ([0-9.]+)s", text, re.IGNORECASE)
        if match:
            wait = float(match.group(1))

    if wait is None or wait > MAX_RETRY_WAIT_SECONDS:
        return None
    return wait


class LLMProvider(Protocol):
    """What the rest of the code is allowed to assume about a provider."""

    name: str
    model: str

    def chat(self, messages: list[Message], temperature: float = LLM_TEMPERATURE) -> str:
        """Return a complete answer."""
        ...

    def stream(
        self, messages: list[Message], temperature: float = LLM_TEMPERATURE
    ) -> Iterator[str]:
        """Yield answer fragments as they are produced."""
        ...


class OllamaProvider:
    """Local generation through an Ollama server."""

    name = "ollama"

    # Config is read inside __init__, not bound as a default argument, so that
    # settings are resolved when a provider is built rather than when this module
    # is first imported.
    def __init__(self, model: str | None = None, base_url: str | None = None):
        self.model = model or LLM_MODEL
        self.base_url = base_url or OLLAMA_BASE_URL

    def _client(self):
        import ollama

        return ollama.Client(host=self.base_url)

    def chat(self, messages: list[Message], temperature: float = LLM_TEMPERATURE) -> str:
        response = self._client().chat(
            model=self.model,
            messages=messages,
            options={"temperature": temperature},
        )
        return response.message.content or ""

    def stream(
        self, messages: list[Message], temperature: float = LLM_TEMPERATURE
    ) -> Iterator[str]:
        for part in self._client().chat(
            model=self.model,
            messages=messages,
            options={"temperature": temperature},
            stream=True,
        ):
            piece = part.message.content
            if piece:
                yield piece


class OpenAICompatProvider:
    """Generation through any OpenAI-compatible chat completions endpoint."""

    name = "openai_compat"

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        fallbacks: list[str] | None = None,
    ):
        resolved_key = OPENAI_COMPAT_API_KEY if api_key is None else api_key
        if not resolved_key:
            raise ValueError(
                "OPENAI_COMPAT_API_KEY is not set. Add it to .env, or set "
                "LLM_PROVIDER=ollama to generate locally instead."
            )
        self.model = model or OPENAI_COMPAT_MODEL
        self.base_url = base_url or OPENAI_COMPAT_BASE_URL
        self.fallbacks = list(OPENAI_COMPAT_MODEL_FALLBACKS if fallbacks is None else fallbacks)
        self._api_key = resolved_key

    def _client(self):
        from openai import OpenAI

        return OpenAI(base_url=self.base_url, api_key=self._api_key)

    def _call(self, make_request: Callable[[str], Any]) -> Any:
        """Run a request, moving to the next model when this one is gone.

        The model in use is changed on the instance rather than only for this
        call, so a container running the day after a retirement does not pay for
        a failed first attempt on every single question.
        """
        candidates = [self.model, *[m for m in self.fallbacks if m != self.model]]
        last_error: Exception | None = None
        # At most one wait per request, whatever happens afterwards. Sleeping
        # once per candidate could add twenty seconds to a single question,
        # which outlives the client that is waiting for it.
        slept = False

        for index, model in enumerate(candidates):
            try:
                return make_request(model)
            except Exception as err:  # noqa: BLE001 - re-raised below
                wait = None if slept else _retry_after_seconds(err)
                if wait is not None:
                    logger.warning(f"Rate limited, waiting {wait:.1f}s and trying once more")
                    slept = True
                    time.sleep(wait)
                    try:
                        return make_request(model)
                    except Exception as retry_err:  # noqa: BLE001 - re-raised below
                        err = retry_err

                last_error = err
                if not _is_model_gone(err) or index == len(candidates) - 1:
                    raise

                nxt = candidates[index + 1]
                logger.error(f"Model {model} is unavailable, falling back to {nxt}: {err}")
                self.model = nxt

        raise last_error if last_error is not None else RuntimeError("No model was tried")

    def chat(self, messages: list[Message], temperature: float = LLM_TEMPERATURE) -> str:
        response = self._call(
            lambda model: self._client().chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
            )
        )
        return response.choices[0].message.content or ""

    def stream(
        self, messages: list[Message], temperature: float = LLM_TEMPERATURE
    ) -> Iterator[str]:
        # The fallback happens while the stream is being opened, which is where a
        # missing model fails. Once tokens are flowing the answer has started and
        # switching models mid sentence would be worse than an error.
        stream = self._call(
            lambda model: self._client().chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                stream=True,
            )
        )
        for chunk in stream:
            if not chunk.choices:
                continue
            piece = chunk.choices[0].delta.content
            if piece:
                yield piece

    def available_models(self) -> set[str]:
        """Model ids the endpoint says it serves. Empty when it cannot be asked."""
        try:
            return {m.id for m in self._client().models.list().data}
        except Exception as err:  # noqa: BLE001 - a check must never break startup
            logger.warning(f"Could not list models: {err}")
            return set()


def build_provider(provider_name: str) -> LLMProvider:
    """Construct a provider by name. Raises ValueError on an unknown name."""
    if provider_name == "ollama":
        return OllamaProvider()
    if provider_name == "openai_compat":
        return OpenAICompatProvider()
    raise ValueError(
        f"Unknown LLM_PROVIDER '{provider_name}'. Use 'ollama' or 'openai_compat'."
    )


@lru_cache(maxsize=1)
def get_provider() -> LLMProvider:
    """The provider selected by configuration, built once per process."""
    provider = build_provider(LLM_PROVIDER)
    logger.info(f"LLM provider: {provider.name} (model {provider.model})")
    return provider


def build_provider_with_key(api_key: str) -> LLMProvider:
    """A one request provider using a key the caller supplied.

    Someone who brings their own key is spending their own quota, so they are
    not charged against the shared budget. Built fresh every time and never
    cached, because caching it would mean holding one person's credential in
    process memory for the life of the server. The key is never logged.
    """
    return OpenAICompatProvider(api_key=api_key)


def check_configured_model() -> str | None:
    """Log loudly when the configured model is not one the provider serves.

    Returns the problem as a string, or None when all is well or the question
    does not apply. Never raises: this runs at startup, and a provider that will
    not answer a model list is not a reason to refuse to boot.
    """
    provider = get_provider()
    if getattr(provider, "name", "") != "openai_compat":
        return None

    available = provider.available_models()  # type: ignore[attr-defined]
    if not available or provider.model in available:
        return None

    usable = [m for m in getattr(provider, "fallbacks", []) if m in available]
    problem = (
        f"Configured model {provider.model} is not served by "
        f"{getattr(provider, 'base_url', 'the provider')}. "
        + (f"Falling back to {usable[0]} on first use." if usable else "No fallback is available.")
    )
    logger.error(problem)
    return problem
