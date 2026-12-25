"""SIEM payload formatters for audit-destination delivery (M07).

Each :class:`backend.models.audit.destinations.AuditDestination` has a
``kind`` field selecting one of the format profiles below. The worker
calls :func:`format_for_kind` to produce the body bytes plus any
kind-specific HTTP headers a SIEM expects.

Why per-kind formats matter: SIEMs are ingestion-shape-strict.
Splunk HEC refuses payloads without the ``event`` envelope; Elastic
Common Schema (ECS) ingest pipelines key on the ``event.action`` /
``event.category`` / ``event.outcome`` triple. A generic JSON dump
that isn't shaped to the receiver's schema lands in their indexer
unparsed and falls out of every pre-built SOC dashboard. Building
the shape at the sender is the smallest change that keeps existing
SIEM dashboards working without operator-side ETL.
"""

from __future__ import annotations

import json
from typing import Any

from backend.core.ops.audit_streaming import build_payload
from backend.models.audit.destinations import (
    ALL_KINDS,
    KIND_ELASTIC_ECS,
    KIND_GENERIC,
    KIND_SPLUNK_HEC,
)

# Categorisation hints that map Lodge's event_type taxonomy to
# Elastic Common Schema's ``event.category`` enumeration. Used by
# the ECS formatter; non-matching events fall back to the generic
# ``"web"`` category. Source of truth:
# https://www.elastic.co/guide/en/ecs/current/ecs-event.html
_ECS_CATEGORY_BY_PREFIX: tuple[tuple[str, str], ...] = (
    ("auth.", "authentication"),
    ("admin.", "configuration"),
    ("dlp.", "intrusion_detection"),
    ("share.", "file"),
    ("embed.", "file"),
    ("ferpa.", "configuration"),
    ("export.", "file"),
    ("tenant.", "configuration"),
    ("audit.", "configuration"),
    ("api.", "web"),
)


def _ecs_category(event_type: str) -> str:
    for prefix, category in _ECS_CATEGORY_BY_PREFIX:
        if event_type.startswith(prefix):
            return category
    return "web"


def _ecs_action(event_type: str) -> str:
    """Strip the leading namespace so ``admin.gdpr.export`` becomes
    ``gdpr.export`` — keeps ECS ``event.action`` short while leaving
    enough context for SOC analysts to grep on. ``event_type`` itself
    is preserved verbatim under ``lodge.event_type`` for raw matches."""
    if "." in event_type:
        return event_type.split(".", 1)[1]
    return event_type


def format_for_kind(
    kind: str,
    *,
    event_id: str,
    event_type: str,
    outcome: str,
    created_at: str,
    actor_user_id: str | None,
    actor_email: str | None,
    target_type: str | None,
    target_id: str | None,
    ip_address: str | None,
    details: dict[str, Any],
) -> bytes:
    """Return the JSON body bytes appropriate for ``kind``.

    ``generic`` reproduces the legacy envelope so existing
    receivers keep working unchanged.

    ``splunk_hec`` wraps the same fields in Splunk's HEC envelope —
    the receiver-side ingest pipeline indexes ``event_type`` as the
    primary search key and ``host`` for source-attribution.

    ``elastic_ecs`` flattens to ECS top-level fields — ``event.*``,
    ``user.*``, ``client.*``, ``@timestamp`` — that Elastic SIEM
    pre-built rules consume directly.
    """
    if kind == KIND_GENERIC:
        # Delegate to the canonical generic envelope so the two
        # callers (worker and admin "test delivery" endpoint) can
        # never drift in shape. A future field added to
        # build_payload automatically widens the generic-kind
        # output here too.
        body = build_payload(
            event_id=event_id,
            event_type=event_type,
            outcome=outcome,
            created_at=created_at,
            actor_user_id=actor_user_id,
            actor_email=actor_email,
            target_type=target_type,
            target_id=target_id,
            ip_address=ip_address,
            details=details,
        )
    elif kind == KIND_SPLUNK_HEC:
        body = {
            "time": created_at,
            "host": "lodge",
            "source": "lodge:audit",
            "sourcetype": "lodge:audit",
            "event": {
                "id": event_id,
                "event_type": event_type,
                "outcome": outcome,
                "actor_user_id": actor_user_id,
                "actor_email": actor_email,
                "target_type": target_type,
                "target_id": target_id,
                "ip_address": ip_address,
                "details": details,
            },
        }
    elif kind == KIND_ELASTIC_ECS:
        body = {
            "@timestamp": created_at,
            "event": {
                "id": event_id,
                "kind": "event",
                "category": [_ecs_category(event_type)],
                "action": _ecs_action(event_type),
                "outcome": outcome,
                "module": "lodge",
                "dataset": "lodge.audit",
            },
            "user": {
                "id": actor_user_id,
                "email": actor_email,
            },
            "client": {
                "ip": ip_address,
            },
            "lodge": {
                "event_type": event_type,
                "target_type": target_type,
                "target_id": target_id,
                "details": details,
            },
        }
    else:
        # Raise on unhandled kind. The `kind` column has a DB-level
        # CHECK constraint and ALL_KINDS is the application source
        # of truth, so reaching this branch means a developer
        # widened ALL_KINDS without adding the format here. Silently
        # falling back to the generic envelope would mis-deliver
        # mis-shaped payloads to a SIEM that's expecting a specific
        # schema (Splunk HEC, ECS, etc.) — worse than a logged
        # failure that lands in last_error on the destination row
        # for the operator to see immediately.
        raise ValueError(
            f"audit_siem.format_for_kind: unhandled kind {kind!r} "
            f"(known kinds: {sorted(ALL_KINDS)})"
        )
    return json.dumps(body, default=str).encode("utf-8")


def build_delivery_headers(
    *,
    kind: str,
    body: bytes,
    hmac_secret: str,
    auth_header_name: str | None,
    auth_header_value_decrypted: str | None,
    event_type: str,
) -> dict[str, str]:
    """Single source of truth for the outgoing request headers.

    The worker and the admin "test delivery" endpoint both POST
    to the same destinations with the same auth posture; sharing
    one builder removes the divergence risk where a future kind
    requires a kind-specific header (e.g. Splunk HEC's
    ``X-Splunk-Request-Channel``) that one caller adds and the
    other forgets.

    HMAC signature is added ONLY for ``KIND_GENERIC`` — SIEM
    kinds use Bearer-style auth via ``auth_header_value`` so the
    HMAC sig there would be unused noise. The decrypted value is
    accepted as a parameter rather than read from the destination
    so callers control the secret-handling perimeter (worker vs
    admin endpoint each handle decryption with their own error
    semantics).
    """
    from backend.core.ops.audit_streaming import (
        EVENT_HEADER,
        SIGNATURE_HEADER,
        sign_payload,
    )

    headers: dict[str, str] = {
        "Content-Type": "application/json",
        EVENT_HEADER: event_type,
    }
    if kind == KIND_GENERIC:
        headers[SIGNATURE_HEADER] = sign_payload(hmac_secret, body)
    if auth_header_name and auth_header_value_decrypted:
        headers[auth_header_name] = auth_header_value_decrypted
    return headers


__all__ = ["build_delivery_headers", "format_for_kind"]
