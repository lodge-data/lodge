"""Shared helpers for alerting service tests."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


class FakePoster:
    """Captures calls in memory; never raises."""

    def __init__(
        self,
        *,
        status_code: int | None = 200,
        error: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def post(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[int | None, str | None]:
        self.calls.append(
            {
                "url": url,
                "json_body": json_body,
                "headers": headers,
                "timeout": timeout,
            }
        )
        return self.status_code, self.error


NOW = datetime(2026, 4, 24, 12, 0, 0, tzinfo=timezone.utc)
