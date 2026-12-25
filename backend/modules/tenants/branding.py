"""Per-tenant branding.

Stores branding overrides under ``Tenant.settings_json["branding"]``.
No migration needed — ``settings_json`` is already JSONB on ``tenants``.

Logo upload: an admin POSTs to ``/api/admin/tenant/branding/logo``.
The file is stored in object storage; only ``logo_content_type`` is
written to branding settings. The public serve URL
``/api/branding/logo/{tenant_id}`` is computed dynamically by
``public_branding_from_tenant`` whenever ``logo_content_type`` is
set — it is never stored as ``logo_url``. This avoids the validator
conflict where the internal path ``/api/...`` would fail the http(s)
SSRF guard on ``logo_url``.

Operators can also set ``logo_url`` to an external CDN URL via the
PUT endpoint. If both ``logo_url`` and ``logo_content_type`` are set,
``logo_url`` (external CDN) takes precedence in the public response.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import uuid
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session, col, select

from backend.models.tenants.tenants import Tenant

logger = logging.getLogger(__name__)

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_MAX_FIELD_BYTES = 2048

BRANDING_KEY = "branding"


class InvalidBrandingError(ValueError):
    """Raised when a branding payload fails validation. Endpoint maps to 422."""


class BrandingSettings(BaseModel):
    model_config = {"str_strip_whitespace": True}

    display_name: Optional[str] = Field(default=None, max_length=_MAX_FIELD_BYTES)
    logo_url: Optional[str] = Field(
        default=None,
        max_length=_MAX_FIELD_BYTES,
        description="External http(s) URL to a CDN-hosted logo. Null when using uploaded logo.",
    )
    logo_content_type: Optional[str] = Field(
        default=None,
        max_length=64,
        description="MIME type of the uploaded logo. Set only by the upload endpoint. "
        "When set, the public serve URL /api/branding/logo/{tenant_id} is used.",
    )
    primary_color: Optional[str] = Field(default=None, description="Hex color (#RRGGBB).")
    accent_color: Optional[str] = Field(default=None, description="Hex color (#RRGGBB).")
    background_color: Optional[str] = Field(
        default=None, description="Hex color for page background."
    )
    foreground_color: Optional[str] = Field(default=None, description="Hex color for primary text.")
    card_color: Optional[str] = Field(
        default=None, description="Hex color for card/panel backgrounds."
    )
    muted_color: Optional[str] = Field(default=None, description="Hex color for muted backgrounds.")
    border_color: Optional[str] = Field(
        default=None, description="Hex color for borders and dividers."
    )
    destructive_color: Optional[str] = Field(
        default=None, description="Hex color for error/danger states."
    )
    support_email: Optional[str] = Field(default=None, max_length=_MAX_FIELD_BYTES)
    default_theme: Optional[str] = Field(default=None, max_length=16)
    default_locale: Optional[str] = Field(default=None, max_length=16)

    @field_validator("display_name")
    @classmethod
    def _strip_controls_text(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = _CONTROL_CHAR_RE.sub("", value).strip()
        return cleaned or None

    @field_validator("default_theme", mode="before")
    @classmethod
    def _validate_default_theme(cls, value: Optional[str]) -> Optional[str]:
        from backend.modules.tenants.themes import ALLOWED_THEMES as _USER_THEMES

        tenant_themes = _USER_THEMES - {"system"}
        if value is None:
            return None
        if not isinstance(value, str):
            raise InvalidBrandingError(
                f"default_theme must be a string; got {type(value).__name__}"
            )
        cleaned = value.strip().lower()
        if cleaned not in tenant_themes:
            raise InvalidBrandingError(
                f"default_theme {value!r} must be one of {sorted(tenant_themes)} or null"
            )
        return cleaned

    @field_validator("default_locale", mode="before")
    @classmethod
    def _validate_default_locale(cls, value: Optional[str]) -> Optional[str]:
        from backend.modules.tenants.locales import (
            SUPPORTED_LOCALES,
            InvalidLocaleError,
            canonicalize_locale,
        )

        if value is None:
            return None
        if not isinstance(value, str):
            raise InvalidBrandingError(
                f"default_locale must be a string; got {type(value).__name__}"
            )
        try:
            canonical = canonicalize_locale(value)
        except InvalidLocaleError as exc:
            raise InvalidBrandingError(str(exc)) from exc
        if canonical not in SUPPORTED_LOCALES:
            raise InvalidBrandingError(
                f"default_locale {value!r} (canonical {canonical!r}) "
                f"is not in the supported set {sorted(SUPPORTED_LOCALES)}"
            )
        return canonical

    @field_validator("support_email")
    @classmethod
    def _validate_support_email(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = _CONTROL_CHAR_RE.sub("", value).strip()
        if not cleaned:
            return None
        if not _EMAIL_RE.match(cleaned):
            raise InvalidBrandingError(f"support_email {cleaned!r} is not a valid email address")
        return cleaned

    @field_validator("logo_url")
    @classmethod
    def _validate_logo_url(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = _CONTROL_CHAR_RE.sub("", value).strip()
        if not cleaned:
            return None
        from urllib.parse import urlparse

        parsed = urlparse(cleaned)
        if parsed.scheme.lower() not in {"http", "https"}:
            raise InvalidBrandingError(
                f"logo_url must be an http(s) URL; got scheme {parsed.scheme!r}"
            )
        host = parsed.hostname
        if not host:
            raise InvalidBrandingError("logo_url must include a host")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip is not None and (ip.is_loopback or ip.is_private or ip.is_link_local):
            raise InvalidBrandingError(
                f"logo_url host {host!r} is a private/loopback/link-local address; "
                "public HTTPS URLs only"
            )
        return cleaned

    @field_validator(
        "primary_color",
        "accent_color",
        "background_color",
        "foreground_color",
        "card_color",
        "muted_color",
        "border_color",
        "destructive_color",
    )
    @classmethod
    def _validate_hex_color(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not _HEX_COLOR_RE.match(cleaned):
            raise InvalidBrandingError(
                f"color {cleaned!r} must match {_HEX_COLOR_RE.pattern} (e.g. #336699)"
            )
        return cleaned.lower()


class PublicLandingRead(BaseModel):
    """One path of a tenant custom domain and what it opens."""

    model_config = {"extra": "forbid"}

    path: str
    #: ``app`` (the hosted app at ``link``) or ``apps_page`` (the Apps page).
    opens: Literal["app", "apps_page"] = "app"
    link: Optional[str] = None


class PublicBrandingRead(BaseModel):
    """Public subset of BrandingSettings for the unauthenticated /branding endpoint.

    SECURITY: extra="forbid" — every field must be listed explicitly.
    Do not add internal fields (logo_content_type, admin notes, etc.).
    """

    model_config = {"extra": "forbid"}

    display_name: Optional[str]
    logo_url: Optional[str]
    primary_color: Optional[str]
    accent_color: Optional[str]
    background_color: Optional[str]
    foreground_color: Optional[str]
    card_color: Optional[str]
    muted_color: Optional[str]
    border_color: Optional[str]
    destructive_color: Optional[str]
    support_email: Optional[str]
    default_locale: Optional[str]
    default_theme: Optional[str]
    #: The verified custom domain the request arrived on, if any. Set only by
    #: host resolution, never by ``?slug=``.
    custom_domain: Optional[str] = None
    #: The organization's slug, which names it on its Apps page. Set only with
    #: ``custom_domain``.
    organization_slug: Optional[str] = None
    #: That domain's paths that open an app published for the organization.
    #: Each link grants nothing by itself: the app asks its visitor to sign in.
    landings: list[PublicLandingRead] = []


def get_branding(session: Session, *, tenant_id: uuid.UUID) -> BrandingSettings:
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        raise LookupError(f"tenant {tenant_id} not found")
    raw = (tenant.settings_json or {}).get(BRANDING_KEY) or {}
    if not isinstance(raw, dict):
        logger.warning(
            "tenant %s has malformed branding settings (not a dict): %r",
            tenant_id,
            type(raw).__name__,
        )
        return BrandingSettings()
    try:
        return BrandingSettings.model_validate(raw)
    except Exception:
        logger.warning("tenant %s has invalid branding settings; treating as empty", tenant_id)
        return BrandingSettings()


def set_branding(session: Session, *, tenant_id: uuid.UUID, branding: BrandingSettings) -> Tenant:
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        raise LookupError(f"tenant {tenant_id} not found")
    if tenant.status == "deleted" or tenant.deleted_at is not None:
        raise LookupError(f"tenant {tenant_id} is deleted")
    new_settings = dict(tenant.settings_json or {})
    new_settings[BRANDING_KEY] = branding.model_dump(exclude_none=True)
    tenant.settings_json = new_settings
    session.add(tenant)
    session.flush()
    return tenant


def public_branding_from_tenant(tenant: Tenant) -> PublicBrandingRead:
    """Build the public response. If the tenant has an uploaded logo
    (logo_content_type set) and no external logo_url, compute the
    serve URL dynamically so the stored path never trips the validator."""
    raw = (tenant.settings_json or {}).get(BRANDING_KEY) or {}
    branding = BrandingSettings()
    if isinstance(raw, dict):
        try:
            branding = BrandingSettings.model_validate(raw)
        except Exception:
            logger.warning("tenant %s has invalid branding settings; treating as empty", tenant.id)

    # External CDN URL takes precedence; fall back to internal serve path.
    logo_url = branding.logo_url
    if not logo_url and branding.logo_content_type:
        logo_url = f"/api/branding/logo/{tenant.id}"

    return PublicBrandingRead(
        display_name=branding.display_name or tenant.display_name or tenant.name,
        logo_url=logo_url,
        primary_color=branding.primary_color,
        accent_color=branding.accent_color,
        background_color=branding.background_color,
        foreground_color=branding.foreground_color,
        card_color=branding.card_color,
        muted_color=branding.muted_color,
        border_color=branding.border_color,
        destructive_color=branding.destructive_color,
        support_email=branding.support_email,
        default_theme=branding.default_theme,
        default_locale=branding.default_locale,
    )


def get_public_branding(session: Session, *, slug: str) -> Optional[PublicBrandingRead]:
    cleaned_slug = (slug or "").strip().lower()
    if not cleaned_slug:
        return None
    stmt = (
        select(Tenant)
        .where(col(Tenant.slug) == cleaned_slug)
        .where(col(Tenant.deleted_at).is_(None))
    )
    tenant = session.scalar(stmt)
    if tenant is None:
        return None
    return public_branding_from_tenant(tenant)


__all__ = [
    "BRANDING_KEY",
    "BrandingSettings",
    "InvalidBrandingError",
    "PublicBrandingRead",
    "get_branding",
    "get_public_branding",
    "public_branding_from_tenant",
    "set_branding",
]
