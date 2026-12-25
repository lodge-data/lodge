"""How often anyone may try a guest password, per address and per email.

Counted in shared fixed windows (:mod:`backend.core.clients.fixed_window`).
When Redis cannot answer, the attempt is refused: an unmetered password check
is a guessing oracle.
"""

from __future__ import annotations

import logging

from backend.config import settings
from backend.core.clients.fixed_window import count_in_window
from backend.modules.guests.identity import normalized_email

logger = logging.getLogger(__name__)


class AttemptsExhausted(Exception):
    """Too many attempts in this window; ``retry_after`` is in seconds."""

    def __init__(self, retry_after: int) -> None:
        super().__init__("too many password attempts")
        self.retry_after = retry_after


class LimiterUnavailable(Exception):
    """The attempt counter could not be reached, so the attempt is refused."""


def count_attempt(*, address: str, email: str) -> None:
    """Count one attempt against both limits; raise when either is spent.

    Both counters move on every attempt, so trying many emails from one address
    and one email from many addresses are each held. The email is counted as
    sign-in looks it up.
    """

    mailbox = normalized_email(email) or email.strip().lower()
    try:
        window = count_in_window(
            "guest-password",
            [f"address:{address}", f"email:{mailbox}"],
            window_seconds=settings.guest_password_attempt_window_seconds,
        )
    except Exception as exc:
        logger.warning("guest password attempt counter unavailable: %s", type(exc).__name__)
        raise LimiterUnavailable() from exc
    by_address, by_email = window.counts
    if (
        by_address > settings.guest_password_attempts_per_address
        or by_email > settings.guest_password_attempts_per_email
    ):
        raise AttemptsExhausted(retry_after=window.resets_in)


__all__ = ["AttemptsExhausted", "LimiterUnavailable", "count_attempt"]
