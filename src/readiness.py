"""Is the model actually answering, as opposed to is the container running.

`/health` returned 200 for the five days the deployment could not answer a single
question, because it is the app talking about itself. It was true and useless.
The only honest way to know a generation will work is to generate something, so
this asks the provider for two characters and remembers the answer for a while.

The result is cached because this is reachable from outside: without a cache, a
readiness endpoint is a way for anyone to spend the day's budget two tokens at a
time. The cost is that a failure can be up to READY_TTL_SECONDS stale, which is
the right trade when the alternative is a check that cannot be run often.
"""

import logging
import threading
import time

from src.config import LLM_PROVIDER, OPENAI_COMPAT_API_KEY, READY_TTL_SECONDS
from src.llm import LLMProvider, get_provider

logger = logging.getLogger(__name__)

# Short enough that the answer proves the model works, small enough that a probe
# every ten minutes is not a real share of the daily budget.
PROBE = [{"role": "user", "content": "Reply with exactly: OK"}]

_lock = threading.Lock()
_cached: dict | None = None
_checked_at = 0.0


def _probe_applies() -> bool:
    """Whether a real generation is worth attempting at all.

    Locally the provider is Ollama on someone's laptop and a readiness check
    that starts a model load is worse than no check. With no key there is
    nothing to ask.
    """
    return LLM_PROVIDER == "openai_compat" and bool(OPENAI_COMPAT_API_KEY)


def _run_probe(provider: LLMProvider) -> dict:
    started = time.monotonic()
    try:
        answer = provider.chat(PROBE)
    except Exception as err:  # noqa: BLE001 - the point is to report it, not raise
        logger.error(f"Readiness probe failed on model {provider.model}: {err}")
        return {
            "status": "degraded",
            "model": provider.model,
            "error": str(err)[:300],
        }

    return {
        "status": "ready",
        "model": provider.model,
        "took_ms": round((time.monotonic() - started) * 1000),
        "answer": answer.strip()[:20],
    }


def readiness(force: bool = False) -> dict:
    """What to tell a caller asking whether questions will work right now."""
    global _cached, _checked_at

    if not _probe_applies():
        return {"status": "unchecked", "reason": "no cloud provider configured"}

    with _lock:
        age = time.monotonic() - _checked_at
        if _cached is not None and not force and age < READY_TTL_SECONDS:
            return {**_cached, "checked_seconds_ago": round(age)}

        result = _run_probe(get_provider())
        _cached = result
        _checked_at = time.monotonic()
        return {**result, "checked_seconds_ago": 0}


def reset() -> None:
    """Drop the cached answer. For tests, and for a forced re-check."""
    global _cached, _checked_at
    with _lock:
        _cached = None
        _checked_at = 0.0
