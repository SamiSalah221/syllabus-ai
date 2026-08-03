"""Pluggable LLM providers.

Ollama is the default so the project runs locally with no API keys and no data
leaving the machine. Any OpenAI-compatible endpoint (Groq, Gemini, OpenAI) can be
swapped in through configuration, which is what the hosted demo uses and what
keeps the project usable when a local model is unavailable.

Providers expose the same two calls, `chat` and `stream`, so callers never branch
on which one is configured.
"""

import logging
from collections.abc import Iterator
from functools import lru_cache
from typing import Protocol

from src.config import (
    LLM_MODEL,
    LLM_PROVIDER,
    LLM_TEMPERATURE,
    OLLAMA_BASE_URL,
    OPENAI_COMPAT_API_KEY,
    OPENAI_COMPAT_BASE_URL,
    OPENAI_COMPAT_MODEL,
)

logger = logging.getLogger(__name__)

Message = dict[str, str]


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

    def __init__(self, model: str = LLM_MODEL, base_url: str = OLLAMA_BASE_URL):
        self.model = model
        self.base_url = base_url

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
        model: str = OPENAI_COMPAT_MODEL,
        base_url: str = OPENAI_COMPAT_BASE_URL,
        api_key: str = OPENAI_COMPAT_API_KEY,
    ):
        if not api_key:
            raise ValueError(
                "OPENAI_COMPAT_API_KEY is not set. Add it to .env, or set "
                "LLM_PROVIDER=ollama to generate locally instead."
            )
        self.model = model
        self.base_url = base_url
        self._api_key = api_key

    def _client(self):
        from openai import OpenAI

        return OpenAI(base_url=self.base_url, api_key=self._api_key)

    def chat(self, messages: list[Message], temperature: float = LLM_TEMPERATURE) -> str:
        response = self._client().chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature,
        )
        return response.choices[0].message.content or ""

    def stream(
        self, messages: list[Message], temperature: float = LLM_TEMPERATURE
    ) -> Iterator[str]:
        stream = self._client().chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature,
            stream=True,
        )
        for chunk in stream:
            if not chunk.choices:
                continue
            piece = chunk.choices[0].delta.content
            if piece:
                yield piece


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
