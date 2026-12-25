"""Notification subscriptions + dispatch.

Storage and a dispatcher that converts DomainEvents into
Notification rows per subscription.
"""

from backend.modules.notifications.dispatch import (
    count_unread,
    dispatch_event_now,
    dispatch_recent_events,
    list_inbox,
    list_inbox_with_actor,
    mark_all_read,
    mark_read,
    missing_targets,
)
from backend.modules.notifications.email import (
    DigestMessage,
    EmailDigestResult,
    EmailSender,
    default_sender,
    dispatch_email_digests,
    get_digest_pref,
    upsert_digest_pref,
)
from backend.modules.notifications.slack import (
    MAX_SEND_ATTEMPTS,
    SlackDeliveryResult,
    dispatch_slack,
)
from backend.modules.notifications.subscriptions import (
    DELIVERY_CHANNELS,
    DuplicateSubscriptionError,
    UnknownDeliveryError,
    create_subscription,
    delete_subscription,
    get_subscription,
    list_subscriptions_for_event,
    list_user_subscriptions,
    pause_subscription,
    resume_subscription,
    update_subscription,
    verb_matches_patterns,
)

__all__ = [
    "DELIVERY_CHANNELS",
    "DigestMessage",
    "DuplicateSubscriptionError",
    "EmailDigestResult",
    "EmailSender",
    "MAX_SEND_ATTEMPTS",
    "SlackDeliveryResult",
    "UnknownDeliveryError",
    "count_unread",
    "create_subscription",
    "default_sender",
    "delete_subscription",
    "dispatch_email_digests",
    "dispatch_event_now",
    "dispatch_recent_events",
    "dispatch_slack",
    "get_digest_pref",
    "get_subscription",
    "list_inbox",
    "list_inbox_with_actor",
    "missing_targets",
    "list_subscriptions_for_event",
    "list_user_subscriptions",
    "mark_all_read",
    "mark_read",
    "pause_subscription",
    "resume_subscription",
    "update_subscription",
    "upsert_digest_pref",
    "verb_matches_patterns",
]
