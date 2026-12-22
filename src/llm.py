"""Pluggable LLM providers.

Ollama is the default so the project runs locally with no API keys and no data
leaving the machine. Any OpenAI-compatible endpoint (Groq, Gemini, OpenAI) can be
swapped in through configuration, which is what the hosted demo uses and what
keeps the project usable when a local model is unavailable.

Providers expose the same two calls, `chat` and `stream`, so callers never branch
on which one is configured.
"""

import logging
import math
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


_RATE_LIMITED = re.compile(r"error code: 429|rate.?limit", re.IGNORECASE)
_DAILY_LIMIT = re.compile(r"per day|\((?:TPD|RPD)\)", re.IGNORECASE)
_TRY_AGAIN = re.compile(r"try again in ((?:[0-9.]+(?:ms|h|m|s))+)", re.IGNORECASE)
_SECONDS_IN = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}

# What to tell a client to wait when the provider did not say. The limit that
# bites is per minute.
DEFAULT_BUSY_SECONDS = 60


class ProviderBusy(Exception):
    """Every model that could answer is rate limited. Not a fault: ask again."""

    def __init__(self, retry_after: int):
        super().__init__(f"Every model is busy, try again in {retry_after} seconds")
        self.retry_after = retry_after


class ProviderDailyLimit(ProviderBusy):
    """The limit that was hit is the day's, so waiting a minute will not help."""


def _is_rate_limited(err: Exception) -> bool:
    status = getattr(err, "status_code", None)
    if isinstance(status, int):
        return status == 429
    text = str(err)
    # A request too large for the limit also says rate_limit_exceeded. It is a
    # 413, and the answer to it is a shorter request, not another model.
    if "413" in text or "too large" in text.lower():
        return False
    return bool(_RATE_LIMITED.search(text))


def _is_passing_fault(err: Exception) -> bool:
    """A dropped connection or a provider side 5xx, which another try may clear."""
    from openai import APIConnectionError

    status = getattr(err, "status_code", None)
    return isinstance(err, APIConnectionError) or (
        isinstance(status, int) and status >= 500
    )


def _is_model_gone(err: Exception) -> bool:
    return bool(_MODEL_GONE.search(str(err)))


def _retry_after_seconds(err: Exception) -> float | None:
    """How long a rate limited provider asked us to wait, if it said."""
    headers = getattr(getattr(err, "response", None), "headers", None)
    if headers is not None:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw:
            try:
                return float(raw)
            except (TypeError, ValueError):
                pass

    match = _TRY_AGAIN.search(str(err))
    if not match:
        return None
    parts = re.findall(r"([0-9.]+)(ms|h|m|s)", match.group(1).lower())
    return sum(float(number) * _SECONDS_IN[unit] for number, unit in parts)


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

        # No hidden retries: the SDK would wait and resend on a 429 before this
        # module heard about it, when another model was free to answer.
        return OpenAI(base_url=self.base_url, api_key=self._api_key, max_retries=0)

    def _call(self, make_request: Callable[[str], Any]) -> Any:
        """Run a request, moving to another model when this one cannot take it.

        The two reasons to move are different. A retired model is gone for good,
        so the instance moves on and a container running the day after does not
        pay for a failed first attempt on every question. A rate limit is per
        model and clears in a minute, so only this request moves.

        This is the one place that retries: the SDK's own retries are off.
        """
        candidates = [self.model, *[m for m in self.fallbacks if m != self.model]]
        limited: list[tuple[str, Exception]] = []
        last_error: Exception | None = None

        for index, model in enumerate(candidates):
            try:
                return make_request(model)
            except Exception as err:  # noqa: BLE001 - re-raised below
                last_error = err
                if _is_rate_limited(err):
                    logger.warning(f"Model {model} is rate limited: {err}")
                    limited.append((model, err))
                    continue
                if _is_passing_fault(err) and index < len(candidates) - 1:
                    logger.warning(f"Model {model} failed: {type(err).__name__}, trying the next")
                    continue
                if not _is_model_gone(err):
                    raise
                if index == len(candidates) - 1:
                    break
                nxt = candidates[index + 1]
                logger.error(f"Model {model} is unavailable, falling back to {nxt}: {err}")
                if model == self.model:
                    self.model = nxt

        if limited:
            return self._wait_or_give_up(make_request, limited)

        raise last_error if last_error is not None else RuntimeError("No model was tried")

    def _wait_or_give_up(
        self,
        make_request: Callable[[str], Any],
        limited: list[tuple[str, Exception]],
    ) -> Any:
        """No model was free. Wait once if the wait is short, else say how long."""
        # A daily limit does not clear while anyone is waiting, so those models
        # are left out of the reckoning unless there is nothing else.
        waits = [
            (_retry_after_seconds(err), model)
            for model, err in limited
            if not _DAILY_LIMIT.search(str(err))
        ]
        if not waits:
            daily = [_retry_after_seconds(err) for _, err in limited]
            soonest = min((w for w in daily if w is not None), default=3600.0)
            raise ProviderDailyLimit(math.ceil(soonest))

        known = sorted((wait, model) for wait, model in waits if wait is not None)
        if not known:
            raise ProviderBusy(DEFAULT_BUSY_SECONDS)

        wait, model = known[0]
        if wait <= MAX_RETRY_WAIT_SECONDS:
            logger.warning(f"Every model is limited, waiting {wait:.1f}s for {model}")
            time.sleep(wait)
            try:
                return make_request(model)
            except Exception as err:  # noqa: BLE001 - re-raised below
                if not _is_rate_limited(err):
                    raise
                wait = _retry_after_seconds(err) or wait

        raise ProviderBusy(max(1, math.ceil(wait)))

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
