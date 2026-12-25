"""Compatibility facade for outbound webhook delivery."""

from __future__ import annotations

from backend.modules.webhooks.dispatcher_delivery import (
    WEBHOOK_DELIVERY_LAST_ERROR_MAX_LENGTH,
    _attempt_send,
    _upsert_delivery_row,
    dispatch_recent_events,
    tick,
)
from backend.modules.webhooks.dispatcher_security import (
    _canonical_body,
    _is_unsafe_ip,
    _send_url_is_safe,
    _sign,
)
from backend.modules.webhooks.dispatcher_test_delivery import (
    TEST_DELIVERY_VERB,
    TestDeliveryResult,
    dispatch_test_delivery,
)
from backend.modules.webhooks.dispatcher_types import (
    MAX_SEND_ATTEMPTS,
    DispatchResult,
    HttpPoster,
    HttpxPoster,
    PostResult,
)

__all__ = [
    "DispatchResult",
    "HttpPoster",
    "HttpxPoster",
    "MAX_SEND_ATTEMPTS",
    "PostResult",
    "TEST_DELIVERY_VERB",
    "TestDeliveryResult",
    "WEBHOOK_DELIVERY_LAST_ERROR_MAX_LENGTH",
    "dispatch_recent_events",
    "dispatch_test_delivery",
    "tick",
    "_attempt_send",
    "_canonical_body",
    "_is_unsafe_ip",
    "_send_url_is_safe",
    "_sign",
    "_upsert_delivery_row",
]
