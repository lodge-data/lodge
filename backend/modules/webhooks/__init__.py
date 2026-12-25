"""Outbound webhook subscription service + delivery dispatcher.

The ``service`` module owns registration + the verb matcher;
``dispatcher`` reads DomainEvent, POSTs signed payloads, and
records per-(sub, event) history rows. Admin history UI + replay
live alongside.
"""

from backend.modules.webhooks.dispatcher import (
    MAX_SEND_ATTEMPTS,
    TEST_DELIVERY_VERB,
    DispatchResult,
    HttpPoster,
    HttpxPoster,
    PostResult,
    TestDeliveryResult,
    dispatch_recent_events,
    dispatch_test_delivery,
    tick,
)
from backend.modules.webhooks.service import (
    DuplicateSubscriptionError,
    InvalidPatternError,
    InvalidUrlError,
    SubscriptionNotFoundError,
    create_subscription,
    delete_subscription,
    get_subscription,
    list_subscriptions,
    rotate_secret,
    subscriptions_for_event,
    update_subscription,
    verb_matches_patterns,
)

__all__ = [
    "DispatchResult",
    "DuplicateSubscriptionError",
    "HttpPoster",
    "HttpxPoster",
    "InvalidPatternError",
    "InvalidUrlError",
    "MAX_SEND_ATTEMPTS",
    "PostResult",
    "SubscriptionNotFoundError",
    "TEST_DELIVERY_VERB",
    "TestDeliveryResult",
    "create_subscription",
    "delete_subscription",
    "dispatch_recent_events",
    "dispatch_test_delivery",
    "get_subscription",
    "list_subscriptions",
    "rotate_secret",
    "subscriptions_for_event",
    "tick",
    "update_subscription",
    "verb_matches_patterns",
]
