"""The only data Lodge sends to PostHog.

Lodge serves enterprise customers, so analytics carry identifiers, counts,
enumerated codes, durations and booleans, never names, emails, document or
chat content, file text, keys or customer records. This module is the single
gate: every event the server client sends passes :func:`scrub_message`
(installed as the client's ``before_send``), so a capture written anywhere in
the codebase cannot ship a property this file does not name.

A property outside the allowlist, or a value of the wrong shape, drops the
whole event. Dropping is deliberate: a partial event that silently lost a
field reads as real data, and a leaked field cannot be recalled.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from enum import Enum
from typing import Any


class Kind(Enum):
    ID = "id"
    COUNT = "count"
    DURATION_MS = "duration_ms"
    CODE = "code"
    ROUTE = "route"
    BOOL = "bool"


class AnalyticsPropertyError(ValueError):
    """A property is not on the allowlist or does not have the allowed shape."""


#: Short machine codes: enum values, error codes, provider ids, job types.
#: No spaces, so a sentence or a display name cannot pass.
_CODE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,63}")
#: A FastAPI route template such as ``/api/projects/{project_id}/documents``.
_ROUTE = re.compile(r"/[A-Za-z0-9_{}./-]{0,199}")
#: Server ids are UUIDs or ``tenant_<uuid>``; browser anonymous ids are UUIDs.
_DISTINCT_ID = re.compile(
    r"(?:tenant_)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)

ALLOWED_PROPERTIES: Mapping[str, Kind] = {
    # Identifiers.
    "tenant_id": Kind.ID,
    "project_id": Kind.ID,
    "user_id": Kind.ID,
    "signup_id": Kind.ID,
    "invoice_id": Kind.ID,
    "app_workspace_id": Kind.ID,
    #: The organization and app whose "Built with Lodge" badge led to a signup.
    "referral_tenant_id": Kind.ID,
    "referral_app_workspace_id": Kind.ID,
    # Codes.
    "environment": Kind.CODE,
    "asset_kind": Kind.CODE,
    "provider": Kind.CODE,
    "reason": Kind.CODE,
    "metric": Kind.CODE,
    "plan": Kind.CODE,
    "previous_plan": Kind.CODE,
    "billing_interval": Kind.CODE,
    #: The template key a signup started from (``self_serve_use_case_templates``).
    "starting_use_case": Kind.CODE,
    "previous_billing_interval": Kind.CODE,
    "billing_state": Kind.CODE,
    "auth_method": Kind.CODE,
    "job_type": Kind.CODE,
    "error_code": Kind.CODE,
    "exception_type": Kind.CODE,
    "method": Kind.CODE,
    "route": Kind.ROUTE,
    #: Where a public app showed its badge: ``chrome`` or ``sign_in``.
    "surface": Kind.CODE,
    #: Whether a signup's referral code named a known app: ``resolved`` or ``unresolved``.
    "referral_status": Kind.CODE,
    #: A signup's first-touch campaign tags, sent only when they are short codes.
    "utm_source": Kind.CODE,
    "utm_medium": Kind.CODE,
    "utm_campaign": Kind.CODE,
    # Counts and amounts.
    "status_code": Kind.COUNT,
    "attempt": Kind.COUNT,
    "threshold_pct": Kind.COUNT,
    "amount_microusd": Kind.COUNT,
    "item_count": Kind.COUNT,
    # Durations.
    "duration_ms": Kind.DURATION_MS,
    # Flags.
    "will_retry": Kind.BOOL,
    "self_serve": Kind.BOOL,
}

#: Every event name the server sends. Product events plus the three
#: PostHog system events the client library builds for us.
FUNNEL_EVENTS = frozenset(
    {
        "signup_requested",
        "signup_email_verified",
        "workspace_provisioned",
        "first_login",
        "ai_key_connected",
        "embeddings_configured",
        "mcp_connected",
        "first_data_added",
        "first_entities_resolved",
        "first_app_published",
        "teammate_invited",
    }
)
BILLING_EVENTS = frozenset(
    {
        "allowance_threshold_reached",
        "spend_cap_reached",
        "invoice_finalized",
        "invoice_paid",
        "payment_failed",
        "billing_restricted",
        "billing_restored",
        "trial_started",
        "trial_converted",
        "plan_changed",
        "plan_cancellation_scheduled",
        "plan_cancellation_withdrawn",
        "plan_ended",
    }
)
HEALTH_EVENTS = frozenset({"ai_refused", "job_failed", "api_error"})
#: The shared-app growth loop: a published app's badge seen and clicked, and
#: the signups it brought.
REFERRAL_EVENTS = frozenset({"app_badge_viewed", "app_badge_clicked", "referral_signup_requested"})
ALLOWED_EVENTS = FUNNEL_EVENTS | BILLING_EVENTS | HEALTH_EVENTS | REFERRAL_EVENTS
_SYSTEM_EVENTS = frozenset({"$exception", "$create_alias", "$groupidentify"})

#: Properties the posthog library adds itself. Runtime facts only.
_LIBRARY_PROPERTIES = frozenset(
    {
        "$geoip_disable",
        "$is_server",
        "$lib",
        "$lib_feature",
        "$lib_version",
        "$os",
        "$os_distro",
        "$os_version",
        "$python_runtime",
        "$python_version",
        "$process_person_profile",
        "$exception_level",
    }
)
#: Group properties set by :func:`group_identify` on the ``tenant`` group.
_GROUP_SET_PROPERTIES = frozenset({"plan", "billing_state", "self_serve"})
_REDACTED = "<redacted>"


def clean_value(key: str, value: Any) -> Any:
    """Return ``value`` normalized for ``key``, or raise if it is not allowed."""

    kind = ALLOWED_PROPERTIES.get(key)
    if kind is None:
        raise AnalyticsPropertyError(f"property {key!r} is not on the analytics allowlist")
    if kind is Kind.ID:
        try:
            return str(value if isinstance(value, uuid.UUID) else uuid.UUID(str(value)))
        except ValueError as exc:
            raise AnalyticsPropertyError(f"property {key!r} must be a UUID") from exc
    if kind is Kind.BOOL:
        if not isinstance(value, bool):
            raise AnalyticsPropertyError(f"property {key!r} must be a boolean")
        return value
    if kind in (Kind.COUNT, Kind.DURATION_MS):
        allowed = int if kind is Kind.COUNT else (int, float)
        if isinstance(value, bool) or not isinstance(value, allowed) or value < 0:
            raise AnalyticsPropertyError(f"property {key!r} must be a non-negative number")
        return value
    pattern = _ROUTE if kind is Kind.ROUTE else _CODE
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise AnalyticsPropertyError(f"property {key!r} must be a short code")
    return value


def clean_properties(properties: Mapping[str, Any]) -> dict[str, Any]:
    """Validate every property; ``None`` values are omitted."""

    return {key: clean_value(key, value) for key, value in properties.items() if value is not None}


def clean_distinct_id(value: Any) -> str:
    text = str(value)
    if not _DISTINCT_ID.fullmatch(text):
        raise AnalyticsPropertyError("distinct_id must be a UUID or tenant_<uuid>")
    return text


def _clean_groups(groups: Any) -> dict[str, str]:
    if not isinstance(groups, Mapping) or set(groups) - {"tenant"}:
        raise AnalyticsPropertyError("only the tenant group is allowed")
    return {"tenant": clean_value("tenant_id", groups["tenant"])} if groups else {}


def _redact_exception_list(exceptions: Any) -> list[dict[str, Any]]:
    """Keep the exception type and code frames; drop messages and locals.

    An exception message routinely carries the data the code was handling
    ("entity 'Acme Corp' not found"), so it never leaves the process. The type
    and stack frames identify and group the failure without it.
    """

    if not isinstance(exceptions, list):
        raise AnalyticsPropertyError("$exception_list must be a list")
    cleaned: list[dict[str, Any]] = []
    for entry in exceptions:
        if not isinstance(entry, Mapping):
            raise AnalyticsPropertyError("$exception_list entries must be objects")
        item = dict(entry)
        item["value"] = _REDACTED
        frames = (
            item.get("stacktrace", {}).get("frames")
            if isinstance(item.get("stacktrace"), Mapping)
            else None
        )
        if isinstance(frames, list):
            for frame in frames:
                if isinstance(frame, dict):
                    frame.pop("code_variables", None)
                    frame.pop("vars", None)
        cleaned.append(item)
    return cleaned


def _clean_system_property(event: str, key: str, value: Any) -> Any:
    if key in _LIBRARY_PROPERTIES:
        return value
    if key == "$groups":
        return _clean_groups(value)
    if event == "$exception" and key == "$exception_list":
        return _redact_exception_list(value)
    if event == "$create_alias" and key in {"alias", "distinct_id"}:
        return clean_distinct_id(value)
    if event == "$groupidentify":
        if key == "$group_type":
            if value != "tenant":
                raise AnalyticsPropertyError("only the tenant group is allowed")
            return value
        if key == "$group_key":
            return clean_value("tenant_id", value)
        if key == "$group_set":
            if not isinstance(value, Mapping) or set(value) - _GROUP_SET_PROPERTIES:
                raise AnalyticsPropertyError("tenant group properties are not allowlisted")
            return clean_properties(value)
    raise AnalyticsPropertyError(f"property {key!r} is not allowed on {event}")


def scrub_message(message: dict[str, Any]) -> dict[str, Any]:
    """Return ``message`` with only allowlisted content, or raise.

    ``message`` is the event dict the posthog client is about to queue.
    """

    event = message.get("event")
    if event not in ALLOWED_EVENTS and event not in _SYSTEM_EVENTS:
        raise AnalyticsPropertyError(f"event {event!r} is not an allowlisted analytics event")
    properties = message.get("properties") or {}
    if not isinstance(properties, Mapping):
        raise AnalyticsPropertyError("properties must be an object")
    cleaned: dict[str, Any] = {}
    for key, value in properties.items():
        if value is None:
            continue
        if key.startswith("$") or event in _SYSTEM_EVENTS and key in {"alias", "distinct_id"}:
            cleaned[key] = _clean_system_property(str(event), key, value)
        else:
            cleaned[key] = clean_value(key, value)
    return {
        **message,
        "distinct_id": clean_distinct_id(message.get("distinct_id")),
        "properties": cleaned,
    }


__all__ = [
    "ALLOWED_EVENTS",
    "ALLOWED_PROPERTIES",
    "AnalyticsPropertyError",
    "BILLING_EVENTS",
    "FUNNEL_EVENTS",
    "HEALTH_EVENTS",
    "Kind",
    "clean_distinct_id",
    "clean_properties",
    "clean_value",
    "scrub_message",
]
