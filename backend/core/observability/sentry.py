"""Optional Sentry SDK integration.

Activates only when `LODGE_SENTRY_DSN` is set; otherwise no-op so
the container ships with Sentry support but doesn't phone home unless
the operator opts in.

Performance tracing is also off by default — set
`LODGE_SENTRY_TRACES_SAMPLE_RATE` to a value between 0 and 1 to
enable.
"""

from __future__ import annotations

import logging
import re
from typing import Any, cast

from backend.config import settings

logger = logging.getLogger(__name__)

# Paths whose next segment is a bearer capability (the token is the
# credential). nginx logs them in its redacted ``capability`` format; events
# sent to Sentry must not carry them either.
_CAPABILITY_PATH = re.compile(r"(/api/(?:objects|media|embeds|share-links|public-apps)/)[^/?#]+")


def scrub_capability_urls(event: dict[str, Any]) -> dict[str, Any]:
    """Replace capability tokens in an event's request URL with a placeholder."""
    request = event.get("request")
    if isinstance(request, dict) and isinstance(request.get("url"), str):
        request["url"] = _CAPABILITY_PATH.sub(r"\1<capability>", request["url"])
    return event


def configure_sentry() -> bool:
    """Initialize Sentry if `sentry_dsn` is set.

    Returns True if Sentry was configured, False if it was skipped
    (no DSN). Catches import errors so the container still starts even
    if the sentry-sdk install was somehow stripped from the image.
    """
    if not settings.sentry_dsn:
        return False

    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration
        from sentry_sdk.types import Event
    except ImportError:
        logger.warning(
            "LODGE_SENTRY_DSN is set but sentry-sdk is not installed; Sentry will not be enabled"
        )
        return False

    def _before_send(event, _hint):
        """Attach the current request's correlation ID to every Sentry event."""
        try:
            from backend.core.middleware.correlation_id import get_correlation_id

            cid = get_correlation_id()
            if cid is not None:
                tags = event.setdefault("tags", {})
                tags["correlation_id"] = cid
        except Exception:
            pass
        return scrub_capability_urls(event)

    def _before_send_transaction(event: Event, _hint: dict[str, Any]) -> Event:
        return cast(Event, scrub_capability_urls(cast(dict[str, Any], event)))

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.sentry_environment,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        integrations=[
            StarletteIntegration(),
            FastApiIntegration(),
        ],
        send_default_pii=False,
        before_send=_before_send,
        before_send_transaction=_before_send_transaction,
    )
    logger.info(
        "Sentry initialized environment=%s traces_sample_rate=%s",
        settings.sentry_environment,
        settings.sentry_traces_sample_rate,
    )
    return True
