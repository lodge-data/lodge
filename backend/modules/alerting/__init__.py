"""Operator alert routing.

Outbound webhook dispatcher over :class:`AlertChannel` rows. Hooked
into scheduled-task failures as the first emission
site. Future emission sites (audit-chain tamper detected, retention
policy errors, backup failure) land as separate callers to
:func:`dispatch_alert`.
"""

from backend.modules.alerting.service import (
    UNSET,
    AlertChannelError,
    HttpPoster,
    build_payload,
    compute_fingerprint,
    create_channel,
    decrypt_token,
    delete_channel,
    dispatch_alert,
    encrypt_token,
    list_channels,
    recent_delivery,
    update_channel,
)

__all__ = [
    "AlertChannelError",
    "HttpPoster",
    "UNSET",
    "build_payload",
    "compute_fingerprint",
    "create_channel",
    "decrypt_token",
    "delete_channel",
    "dispatch_alert",
    "encrypt_token",
    "list_channels",
    "recent_delivery",
    "update_channel",
]
