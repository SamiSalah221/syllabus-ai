"""Usage numbers that survive a restart.

The counters behind /metrics and the budget live in memory, and this deployment
scales to zero, so they forget everything several times a day. The log does not:
Container Apps ships it to Log Analytics, and scripts/usage_report.py counts
these lines there.

A line carries an event name and the first eight characters of the tenant hash.
Never a question, a course name, a Canvas host or an install id.
"""

import logging

from src.tenancy import DEFAULT_TENANT

logger = logging.getLogger(__name__)


def record(event: str, tenant: str) -> None:
    """Log one thing that happened. The report parses this exact shape."""
    who = "demo" if tenant == DEFAULT_TENANT else tenant[:8]
    logger.info(f"usage event={event} tenant={who}")
