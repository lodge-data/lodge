"""Real HTTP poster implementation for alert delivery.

Kept in a separate module so the service layer has no transitive
httpx import — tests inject a fake poster without pulling httpx
into the import graph at all.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


class HttpxPoster:
    """Live poster that talks to the network via httpx. Returns
    ``(status_code, error)`` — never raises."""

    def post(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[Optional[int], Optional[str]]:
        import httpx

        from backend.core.io.http_body import bounded_request_headers

        try:
            with httpx.Client(timeout=timeout) as client:
                # Streamed and never read: only the status matters, so a
                # receiver's body (even a compressed bomb) is never decoded.
                with client.stream(
                    "POST", url, json=json_body, headers=bounded_request_headers(headers)
                ) as resp:
                    return resp.status_code, None
        except httpx.TimeoutException:
            return None, "timeout"
        except httpx.NetworkError as exc:
            return None, f"network: {type(exc).__name__}"
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning(
                "HttpxPoster: unexpected exception posting alert: %s",
                type(exc).__name__,
            )
            return None, f"error: {type(exc).__name__}"


_default: Optional[HttpxPoster] = None


def default_poster() -> HttpxPoster:
    """Module-level singleton. The scheduler calls this for live
    dispatch; tests inject their own poster via ``dispatch_alert``."""
    global _default
    if _default is None:
        _default = HttpxPoster()
    return _default
