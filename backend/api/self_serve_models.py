"""Public self-serve signup request and response schemas."""

import uuid
from typing import Any

from pydantic import BaseModel, Field, field_validator

from backend.modules.tenants.self_serve_attribution import SignupAttribution, lenient_attribution


class SignupRequest(BaseModel):
    """An email signup. Unknown fields (the billing interval and terms
    checkbox older signup pages sent) are ignored, not refused."""

    #: Honeypot: people never see it, so a value means a bot filled the form.
    website: str = ""
    display_name: str | None = Field(default=None, max_length=256)
    email: str = Field(min_length=3, max_length=320)
    #: What the person wants to build: empty, or 20 to 3900 characters
    #: (checked by ``self_serve.normalize_idea`` with a readable message).
    intended_workflow: str | None = Field(default=None, max_length=8000)
    starting_use_case: str | None = Field(default=None, max_length=64)
    referral_source: str | None = Field(default=None, max_length=128)
    terms_version: str = Field(min_length=10, max_length=32)
    #: The landing page's PostHog anonymous id. Optional: a browser that
    #: blocks analytics signs up the same way. A value that is not a UUID is
    #: ignored rather than refused, so analytics can never block a signup.
    posthog_distinct_id: str | None = Field(default=None, max_length=64)
    #: First-touch attribution kept by the landing page: ``ref`` (a published
    #: app's referral code), ``utm_source``, ``utm_medium``, ``utm_campaign``
    #: and ``first_touch_at``. Optional and never refused: an unknown or
    #: malformed value is stored as unresolved or left out.
    attribution: SignupAttribution | None = None
    #: The plan chosen on the pricing page: ``free``, ``starter`` or
    #: ``growth``. Anything else, or nothing, means Free; it is never refused.
    plan: str | None = Field(default=None, max_length=32)
    #: ``month`` or ``year`` for a paid plan; anything else means monthly.
    interval: str | None = Field(default=None, max_length=16)

    @field_validator("plan", "interval", mode="before")
    @classmethod
    def _lenient_text(cls, value: Any) -> str | None:
        """A choice that is not short text is read as no choice, never refused."""
        if isinstance(value, str) and len(value) <= 16:
            return value
        return None

    @field_validator("attribution", mode="before")
    @classmethod
    def _lenient_attribution(cls, value: Any) -> SignupAttribution | None:
        return lenient_attribution(value)

    @field_validator("posthog_distinct_id")
    @classmethod
    def _uuid_or_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return str(uuid.UUID(value))
        except ValueError:
            return None


class SignupResponse(BaseModel):
    message: str


class UseCaseRead(BaseModel):
    key: str
    name: str
    description: str


class ProvidersRead(BaseModel):
    """Which "Continue with" sign-ins this deployment can complete for a new person."""

    google: bool
    microsoft: bool
