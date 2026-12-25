"""Exception types shared across the runner host."""

from __future__ import annotations


class LodgeUnauthorized(Exception):
    """Lodge rejected the runner token (revoked or wrong)."""


class LodgeUnavailable(Exception):
    """Lodge could not be reached or kept failing after bounded retries."""


class LodgeRequestError(Exception):
    """Lodge answered with a non-retryable error status."""

    def __init__(self, status_code: int, code: str | None, message: str) -> None:
        super().__init__(f"HTTP {status_code}: {code + ': ' if code else ''}{message}")
        self.status_code = status_code
        self.code = code
        self.message = message


class LeaseLost(Exception):
    """Lodge says this runner no longer holds the run (409 or 404)."""

    def __init__(self, status_code: int, code: str | None) -> None:
        super().__init__(f"lease lost (HTTP {status_code}{', ' + code if code else ''})")
        self.status_code = status_code
        self.code = code


class ProtocolError(Exception):
    """Lodge sent a response this runner host cannot interpret."""


class DownloadError(Exception):
    """A capability download failed or did not match its expected size/sha256."""


class RunAborted(Exception):
    """Work on the current run must stop: cancelled, lease lost, or host shutdown."""

    CANCELLED = "cancelled"
    LEASE_LOST = "lease_lost"
    SHUTDOWN = "shutdown"

    def __init__(self, reason: str) -> None:
        super().__init__(f"run aborted: {reason}")
        self.reason = reason


class PreparationError(Exception):
    """The run cannot proceed; the message is reported to Lodge as the failure reason."""
