"""Progress events emitted while calling college sports data providers."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, ClassVar

import httpx

logger = logging.getLogger(__name__)


class ProgressReportingMixin:
    connector_type: ClassVar[str]
    _progress_reporter: Callable[[dict[str, Any]], None] | None

    def set_progress_reporter(
        self,
        reporter: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        self._progress_reporter = reporter

    def _emit_progress(self, payload: dict[str, Any]) -> None:
        if self._progress_reporter is None:
            return
        try:
            self._progress_reporter(payload)
        except Exception:
            logger.debug(
                "Failed to report %s provider progress",
                self.connector_type,
                exc_info=True,
            )


def provider_rate_limit_progress_event(
    *,
    display_name: str,
    path: str,
    response: httpx.Response,
    attempt_number: int,
    max_attempts: int,
    delay_seconds: float | None,
    retrying: bool,
) -> dict[str, Any]:
    if retrying:
        next_attempt = attempt_number + 1
        delay_label = f" in {delay_seconds:g}s" if delay_seconds is not None else ""
        message = (
            f"{display_name} returned HTTP 429 for {path}; "
            f"retrying request {next_attempt} of {max_attempts}{delay_label}"
        )
    elif delay_seconds is None:
        message = (
            f"{display_name} returned HTTP 429 for {path}; "
            "the provider requested a delay beyond the inline wait limit, "
            "so the sync will be retried by Lodge"
        )
    else:
        message = (
            f"{display_name} returned HTTP 429 for {path}; "
            f"request stopped after attempt {attempt_number} of {max_attempts}, "
            "so the sync will be retried by Lodge"
        )
    return {
        "phase": "provider_rate_limited",
        "phase_label": "Waiting on provider rate limit" if retrying else "Provider rate limit",
        "message": message,
        "counts": {
            "status_message": message,
            "provider": display_name,
            "provider_status_code": response.status_code,
            "provider_endpoint": path,
            "provider_retry_attempt": attempt_number,
            "provider_retry_max_attempts": max_attempts,
            "provider_retry_delay_seconds": delay_seconds if retrying else None,
        },
        "recent_errors": [message],
    }
