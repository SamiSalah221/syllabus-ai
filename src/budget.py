"""Keeping one free tier API key alive for a whole campus.

The hosted deployment answers questions on the operator's key, which allows
200,000 tokens a day for everyone put together (it was 100,000 before the
provider retired the models this ran on). Without a ceiling the first person to
open a loop, or the eightieth honest student, silently spends the rest of the
day's budget and everyone after them gets a provider error they cannot act on.

So there are two limits. A per install daily count stops any one browser from
taking the whole day, and a global token budget stops the sum of everyone from
crossing the line the provider actually enforces. Hitting either is a designed
state with a time it clears, not a failure.

Two honest caveats:

Token counts are estimates, four characters to a token, not what the provider
billed. Real usage numbers come back in different shapes per provider and only
after the fact, and a stream does not report them until it finishes. An estimate
that is consistently a little high is exactly what a safety margin wants.

Counters live in memory and reset when the process restarts. This deployment
scales to zero, so a restart means nobody has asked anything for a while, which
is the case where an under count costs least. Persisting them would mean a
database, which is the one thing the stateless design is avoiding.
"""

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from src.config import (
    CHUNK_SIZE,
    GLOBAL_DAILY_TOKEN_BUDGET,
    INSTALL_DAILY_CHATS,
    INSTALL_DAILY_INGESTS,
    MULTI_PROMPT_TOKENS,
    RETRIEVAL_K,
)

logger = logging.getLogger(__name__)

CHARS_PER_TOKEN = 4

# What a chat turn costs before the answer exists: the system prompt, the
# retrieved chunks at full size, and a few turns of history. Charged up front so
# the budget cannot be overrun by requests that are already in flight.
CHAT_OVERHEAD_TOKENS = (RETRIEVAL_K * CHUNK_SIZE) // CHARS_PER_TOKEN + 400


def estimate_tokens(text: str) -> int:
    """Rough token count for a piece of text."""
    return max(1, len(text) // CHARS_PER_TOKEN)


def estimate_chat_cost(question: str, passages: int = RETRIEVAL_K) -> int:
    # A question over several courses is answered from more passages, trimmed to
    # fit the cap on its prompt.
    extra = max(0, passages - RETRIEVAL_K) * CHUNK_SIZE // CHARS_PER_TOKEN
    if extra:
        return min(CHAT_OVERHEAD_TOKENS + extra, MULTI_PROMPT_TOKENS) + estimate_tokens(
            question
        )
    return CHAT_OVERHEAD_TOKENS + estimate_tokens(question)


def estimate_message_tokens(messages: list[dict]) -> int:
    return sum(estimate_tokens(str(m.get("content", ""))) for m in messages)


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def next_reset() -> str:
    """When the counters clear, as an ISO timestamp a client can show."""
    now = datetime.now(timezone.utc)
    midnight = (now + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return midnight.isoformat()


@dataclass(frozen=True)
class Denial:
    """Why a request was refused, and when it would be allowed again."""

    code: str
    detail: str

    def as_response(self) -> dict:
        return {"code": self.code, "detail": self.detail, "retry_at": next_reset()}


INSTALL_QUOTA_MESSAGE = (
    "You have asked SyllabusAI everything it can answer for today. The counter "
    "resets at midnight UTC. Your syllabus and your grades are still here."
)

GLOBAL_BUDGET_MESSAGE = (
    "SyllabusAI has answered as many questions as it can today. It runs on a "
    "free plan shared by everyone using it, and the budget resets at midnight "
    "UTC. Your syllabus and your grades are still here."
)


class Budget:
    """Daily counters for one process."""

    def __init__(
        self,
        global_tokens: int = GLOBAL_DAILY_TOKEN_BUDGET,
        install_chats: int = INSTALL_DAILY_CHATS,
        install_ingests: int = INSTALL_DAILY_INGESTS,
    ):
        self.global_tokens = global_tokens
        self.install_chats = install_chats
        self.install_ingests = install_ingests

        self._lock = threading.Lock()
        self._day = _today()
        self._tokens = 0
        self._chats: dict[str, int] = {}
        self._ingests: dict[str, int] = {}
        self.quota_rejections = 0

    def _roll(self) -> None:
        """Start a new day if the clock has passed midnight. Caller holds the lock."""
        today = _today()
        if today != self._day:
            logger.info(
                f"Budget day rolled from {self._day} to {today} after "
                f"{self._tokens} estimated tokens"
            )
            self._day = today
            self._tokens = 0
            self._chats.clear()
            self._ingests.clear()
            self.quota_rejections = 0

    def check_chat(self, install: str, estimated: int) -> Denial | None:
        """Whether a chat may proceed. Returns why not, or None to allow it."""
        with self._lock:
            self._roll()

            if self._chats.get(install, 0) >= self.install_chats:
                self.quota_rejections += 1
                return Denial("install_quota", INSTALL_QUOTA_MESSAGE)

            if self._tokens + estimated > self.global_tokens:
                self.quota_rejections += 1
                return Denial("global_budget", GLOBAL_BUDGET_MESSAGE)

            # Counted on entry rather than on completion. A request that fails
            # halfway still consumed provider tokens, and counting on the way out
            # would let a client abandon streams to answer for free.
            self._chats[install] = self._chats.get(install, 0) + 1
            self._tokens += estimated
            return None

    def check_extraction(self, install: str, estimated: int) -> Denial | None:
        """Whether pulling structured facts out of a syllabus may proceed.

        Refusing this does not refuse the ingestion. Embedding runs on local CPU
        and costs nothing, so the syllabus still gets indexed and questions still
        work: only the dates and grading table wait until tomorrow.
        """
        with self._lock:
            self._roll()

            if self._ingests.get(install, 0) >= self.install_ingests:
                self.quota_rejections += 1
                return Denial("install_quota", INSTALL_QUOTA_MESSAGE)

            if self._tokens + estimated > self.global_tokens:
                self.quota_rejections += 1
                return Denial("global_budget", GLOBAL_BUDGET_MESSAGE)

            self._ingests[install] = self._ingests.get(install, 0) + 1
            self._tokens += estimated
            return None

    def charge(self, tokens: int) -> None:
        """Add tokens spent beyond what was estimated up front, such as an answer."""
        with self._lock:
            self._roll()
            self._tokens += max(0, tokens)

    def refund(self, tokens: int) -> None:
        """Give back an estimate for a request that never reached the provider.

        Charging on entry is right: a request that fails halfway still spent
        tokens, and charging on the way out would let a client abandon streams
        to answer for free. But a generation that failed before the provider
        answered spent nothing, and the five days this deployment spent returning
        500s on a retired model burned the day's budget for no answers at all.
        The daily chat count is deliberately not refunded, since it is a loop
        stopper rather than a bill.
        """
        with self._lock:
            self._roll()
            self._tokens = max(0, self._tokens - max(0, tokens))

    def snapshot(self) -> dict:
        with self._lock:
            self._roll()
            return {
                "day": self._day,
                "tokens_today": self._tokens,
                "global_budget": self.global_tokens,
                "tokens_remaining": max(0, self.global_tokens - self._tokens),
                "chats_today": sum(self._chats.values()),
                "extractions_today": sum(self._ingests.values()),
                "active_installs": len(set(self._chats) | set(self._ingests)),
                "quota_rejections_today": self.quota_rejections,
                "resets_at": next_reset(),
                "note": "estimated at four characters per token, and reset on restart",
            }

    def reset(self) -> None:
        with self._lock:
            self._day = _today()
            self._tokens = 0
            self._chats.clear()
            self._ingests.clear()
            self.quota_rejections = 0


budget = Budget()
