"""Who owns which syllabus, without asking anyone to make an account.

A hosted deployment serves many students at once, and course ids collide across
schools: course 12345 at one university has nothing to do with course 12345 at
another. Something has to separate them, and the cheapest thing that works is
also the most private one.

The extension generates a random UUID the first time it runs and keeps it in
browser storage. It sends that plus the Canvas hostname on every request, and
this module hashes the pair into a short opaque key that namespaces the vector
collection and the stored summary. There is no account, no email, no password,
and nothing here identifies a person: the install id is a random number that
says "same browser as last time" and nothing more. Folding the hostname in means
one student enrolled at two schools cannot collide with themselves either.

An install id is self-issued, so it is not a security boundary. Someone who
wants to mint a thousand of them can. It separates honest users from each other,
and the daily token budget in src/budget.py is what actually caps the damage.
"""

import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass

from src.config import (
    DEMO_COURSE_BASE,
    DEMO_COURSE_SPAN,
    HOSTED_MODE,
    MAX_TENANT_COLLECTIONS,
)

logger = logging.getLogger(__name__)

# The namespace everything used before tenancy existed: local development, the
# evaluation harness, the Streamlit app, and the bundled demo courses. It keeps
# the original collection and file names so none of that had to be re-ingested.
DEFAULT_TENANT = "local"

_UUID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)

MAX_HOST_CHARS = 253  # the longest a DNS name can be


class TenantWriteDenied(Exception):
    """A caller tried to write somewhere it is not allowed to."""


@dataclass(frozen=True)
class TenantContext:
    """The namespace a request reads and writes in."""

    key: str
    install_id: str | None = None
    canvas_host: str | None = None

    @property
    def is_default(self) -> bool:
        return self.key == DEFAULT_TENANT


DEFAULT_CONTEXT = TenantContext(key=DEFAULT_TENANT)


def is_demo_course(course_id: int) -> bool:
    """Whether this id belongs to a syllabus that ships with the project.

    A narrow band, not everything above the base. Course ids at a large
    university reach six and seven digits, so "anything from 800000 up" would
    have refused real courses outright.
    """
    return DEMO_COURSE_BASE <= course_id < DEMO_COURSE_BASE + DEMO_COURSE_SPAN


def valid_install_id(install_id: str | None) -> bool:
    return bool(install_id) and bool(_UUID_PATTERN.match(install_id or ""))


def tenant_key(install_id: str, canvas_host: str | None) -> str:
    """Hash an install id and Canvas host into an opaque namespace key.

    Truncated to 16 hex characters, which keeps collection names short. The
    inputs are not secrets and the output is not a credential: this is a
    namespace, so collision resistance at 64 bits is generous.
    """
    host = (canvas_host or "").strip().lower()[:MAX_HOST_CHARS]
    digest = hashlib.sha256(f"{install_id}|{host}".encode()).hexdigest()
    return digest[:16]


def resolve_tenant(install_id: str | None, canvas_host: str | None) -> TenantContext:
    """Work out the namespace for a request from its headers.

    Outside hosted mode there is only one namespace, so local development, the
    Streamlit app, and the evaluation harness behave exactly as they did before
    tenancy existed. In hosted mode a request without a usable install id can
    still read the demo courses, which is what the public demo page does.
    """
    if not HOSTED_MODE:
        return DEFAULT_CONTEXT

    if not valid_install_id(install_id):
        return DEFAULT_CONTEXT

    assert install_id is not None
    host = (canvas_host or "").strip().lower()[:MAX_HOST_CHARS]
    return TenantContext(
        key=tenant_key(install_id, host),
        install_id=install_id,
        canvas_host=host or None,
    )


def read_tenant(
    context: TenantContext, course_id: int, tenant_has_own: bool = False
) -> str:
    """The namespace a course should be read from.

    Demo courses come from the shared namespace, so every visitor sees the same
    preloaded syllabi whatever install id they carry. The exception is a student
    whose own course id collides with one of them: their syllabus wins, because
    it is the one they are looking at.
    """
    if is_demo_course(course_id) and not tenant_has_own:
        return DEFAULT_TENANT
    return context.key


def write_tenant(context: TenantContext, course_id: int) -> str:
    """The namespace a course should be written to, or an error explaining why not.

    Only one thing is refused: ingesting into the shared namespace on a hosted
    deployment, which is what a request with no install id would otherwise do.

    Nothing is refused on the basis of the course id. It used to be, and that was
    a mistake: a student whose real course happens to fall in the demo band was
    told their own syllabus could not be ingested. The bundled courses do not
    need that protection anyway, because a write from an install lands in that
    install's own namespace and cannot reach the shared one.
    """
    if HOSTED_MODE and context.is_default:
        raise TenantWriteDenied(
            "This server needs an install id to keep your syllabus separate from "
            "everyone else's. Reinstall the extension if this keeps happening."
        )

    return context.key


class CollectionRegistry:
    """Least recently touched eviction for per install collections.

    The server holds no state a client cannot rebuild, so throwing away an old
    course is safe: the next question re-ingests it from the copy the extension
    kept. Without this a container with a 1 GiB memory limit would accumulate
    collections until it fell over.

    In memory on purpose. A restart forgets the touch times, and the collections
    it forgets about are orphaned on a disk that scale to zero is about to
    discard anyway.
    """

    def __init__(self, capacity: int = MAX_TENANT_COLLECTIONS):
        self.capacity = capacity
        self._touched: dict[tuple[str, int], float] = {}
        self._lock = threading.Lock()

    def touch(self, tenant: str, course_id: int) -> None:
        if tenant == DEFAULT_TENANT:
            # The shared namespace holds the demo corpus and local data. Neither
            # is a candidate for eviction.
            return
        with self._lock:
            self._touched[(tenant, course_id)] = time.monotonic()

    def forget(self, tenant: str, course_id: int) -> None:
        with self._lock:
            self._touched.pop((tenant, course_id), None)

    def overflow(self) -> list[tuple[str, int]]:
        """Collections to delete, oldest touch first, to get back under capacity."""
        with self._lock:
            if len(self._touched) <= self.capacity:
                return []
            ordered = sorted(self._touched.items(), key=lambda item: item[1])
            excess = len(self._touched) - self.capacity
            return [key for key, _ in ordered[:excess]]

    def size(self) -> int:
        with self._lock:
            return len(self._touched)

    def tenants(self) -> int:
        with self._lock:
            return len({tenant for tenant, _ in self._touched})

    def clear(self) -> None:
        with self._lock:
            self._touched.clear()


registry = CollectionRegistry()


def evict_overflow() -> int:
    """Delete the least recently touched collections past capacity."""
    from src.store import delete_course

    victims = registry.overflow()
    for tenant, course_id in victims:
        try:
            delete_course(course_id, tenant)
        except Exception as e:
            # An eviction that fails is not worth failing a request over: the
            # client can always rebuild, and the next request tries again.
            logger.warning(f"Could not evict collection for course {course_id}: {e}")
        registry.forget(tenant, course_id)

    if victims:
        logger.info(f"Evicted {len(victims)} collections, capacity {registry.capacity}")
    return len(victims)
