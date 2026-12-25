"""Where a self-serve signup came from: the link that first brought the visitor.

The landing page keeps the first link's ``ref`` code and ``utm_*`` tags for 30
days and sends them with the signup. A ``ref`` from a published app's "Built
with Lodge" badge resolves to the organization and app that sent the visitor.

Attribution never refuses a signup. The request model cleans every value
instead of rejecting it, so a missing, malformed or unknown code still signs
up: a code that cannot be resolved is stored as ``unresolved`` (the code
itself only when it has the shape of a code), and a tag that is not short
printable text is left out.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import (
    BaseModel,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)
from sqlmodel import Session

from backend.models.access.self_serve_signups import SelfServeSignup
from backend.modules.public_apps.badge import resolve_referral_code

#: The characters a stored code may have. Anything else is a malformed code.
_REF_SHAPE = re.compile(r"[A-Za-z0-9_-]{1,64}")
#: A tag is at most 128 characters with no control characters.
_TAG_SHAPE = re.compile(r"[^\x00-\x1f\x7f]{1,128}")
#: How long the landing page keeps a first touch; an older or future time is not trusted.
FIRST_TOUCH_WINDOW = timedelta(days=31)
_CLOCK_SKEW = timedelta(minutes=5)

REFERRAL_RESOLVED = "resolved"
REFERRAL_UNRESOLVED = "unresolved"
ATTRIBUTION_COLUMNS = (
    "referral_code",
    "referral_status",
    "referral_tenant_id",
    "referral_app_workspace_id",
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "first_touch_at",
)


def _cleaned(value: Any, shape: re.Pattern[str]) -> str | None:
    """``value`` stripped when it is text of ``shape``, else ``None``."""

    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if shape.fullmatch(value) else None


class SignupAttribution(BaseModel):
    """The first-touch attribution a signup carries. Every field is optional and lenient."""

    model_config = {"extra": "ignore"}

    ref: str | None = None
    #: Whether any ``ref`` was sent, so a malformed one is still counted.
    ref_received: bool = False
    utm_source: str | None = None
    utm_medium: str | None = None
    utm_campaign: str | None = None
    first_touch_at: datetime | None = None

    @model_validator(mode="before")
    @classmethod
    def _note_ref(cls, data: Any) -> Any:
        if isinstance(data, dict):
            raw = data.get("ref")
            data = {**data, "ref_received": isinstance(raw, str) and bool(raw.strip())}
        return data

    @field_validator("ref", mode="before")
    @classmethod
    def _ref(cls, value: Any) -> str | None:
        return _cleaned(value, _REF_SHAPE)

    @field_validator("utm_source", "utm_medium", "utm_campaign", mode="before")
    @classmethod
    def _tag(cls, value: Any) -> str | None:
        return _cleaned(value, _TAG_SHAPE)

    @field_validator("first_touch_at", mode="wrap")
    @classmethod
    def _time(cls, value: Any, handler: ValidatorFunctionWrapHandler) -> datetime | None:
        try:
            parsed = handler(value)
        except ValidationError:
            return None
        if parsed is not None and parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed

    def is_empty(self) -> bool:
        return not (self.ref_received or self.utm_source or self.utm_medium or self.utm_campaign)


def lenient_attribution(value: Any) -> SignupAttribution | None:
    """``value`` as attribution, or ``None`` when it is absent or not an object."""

    if not isinstance(value, dict):
        return None
    attribution = SignupAttribution.model_validate(value)
    return None if attribution.is_empty() else attribution


def _trusted_first_touch(value: datetime | None, now: datetime) -> datetime | None:
    if value is None or value > now + _CLOCK_SKEW or value < now - FIRST_TOUCH_WINDOW:
        return None
    return value


def _referral_fields(session: Session, attribution: SignupAttribution) -> dict[str, Any]:
    if not attribution.ref_received:
        return {}
    source = resolve_referral_code(session, attribution.ref) if attribution.ref else None
    if source is None:
        return {"referral_code": attribution.ref, "referral_status": REFERRAL_UNRESOLVED}
    return {
        "referral_code": attribution.ref,
        "referral_status": REFERRAL_RESOLVED,
        "referral_tenant_id": source.tenant_id,
        "referral_app_workspace_id": source.app_workspace_id,
    }


def attribution_fields(
    session: Session, attribution: SignupAttribution | None, *, now: datetime
) -> dict[str, Any]:
    """The signup columns ``attribution`` sets, every attribution column included."""

    fields: dict[str, Any] = dict.fromkeys(ATTRIBUTION_COLUMNS)
    if attribution is None:
        return fields
    fields.update(
        utm_source=attribution.utm_source,
        utm_medium=attribution.utm_medium,
        utm_campaign=attribution.utm_campaign,
        first_touch_at=_trusted_first_touch(attribution.first_touch_at, now),
    )
    fields.update(_referral_fields(session, attribution))
    return fields


def has_attribution(row: SelfServeSignup) -> bool:
    return row.referral_status is not None or any(
        (row.utm_source, row.utm_medium, row.utm_campaign)
    )


__all__ = [
    "ATTRIBUTION_COLUMNS",
    "REFERRAL_RESOLVED",
    "REFERRAL_UNRESOLVED",
    "SignupAttribution",
    "attribution_fields",
    "has_attribution",
    "lenient_attribution",
]
