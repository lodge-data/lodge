"""Per-user locale preferences.

The per-user theme preferences module ships the same shape; this
module is the parallel structure for i18n: one user-side
preference + one tenant default + a public field on the unauth
branding endpoint so the login page renders the right language
before sign-in.

Resolution order (frontend uses this; documented here so the
single source of truth is server-side):

  1. ``user.locale_preference`` if set
  2. ``tenant.branding.default_locale`` if set
  3. ``"en"`` (the always-supported fallback)

Allowed values: members of :data:`SUPPORTED_LOCALES`, which
currently covers English, Spanish, Brazilian Portuguese, French,
Simplified Chinese, and Traditional Chinese.

BCP-47 shape:
  - 2-3 letter language subtag (``en``, ``pt``)
  - optional region subtag (``en-US``, ``pt-BR``)
  - optional script subtag (``zh-Hans-CN``)

The shape regex is permissive — the strictness comes from the
allowlist check. A future ``"de-DE"`` ships by adding ``"de-DE"``
to :data:`SUPPORTED_LOCALES` (no regex change). Region subtag is
case-canonicalized to uppercase, language subtag to lowercase
(BCP-47 convention) so ``EN-us`` and ``en-US`` map to the same
stored row.

Access control:
  - The user-prefs endpoints scope strictly to ``request.user``.
    No admin override path. An admin who wants to set a tenant
    default flips ``BrandingSettings.default_locale`` via the
    branding endpoint instead.
"""

from __future__ import annotations

import re
import uuid
from typing import Optional

from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session

from backend.models.access.users import User
from backend.modules.tenants._user_pref import read_user_pref, write_user_pref

# BCP-47 shape: lang(2-3) [- script(4)] [- region(2-3)].
# We accept the structural shape and let the allowlist enforce
# WHICH tags are supported. Lowercase lang + uppercase region +
# titlecase script is the canonical form (RFC 5646 §2.1.1).
_BCP47_RE = re.compile(
    r"^(?P<lang>[a-z]{2,3})"
    r"(?:-(?P<script>[A-Z][a-z]{3}))?"
    r"(?:-(?P<region>[A-Z]{2}|[0-9]{3}))?$"
)

# Supported locales — the allowlist. Adding a locale here +
# shipping the corresponding translation file is the only
# change required (no migration). The set extends the English
# baseline to Spanish, Brazilian Portuguese, and French — the
# next-largest research-grant markets after English-speaking
# institutions.
SUPPORTED_LOCALES: frozenset[str] = frozenset(
    {"en", "es", "pt-BR", "fr", "ru", "zh-CN", "zh-TW"}
)

# Always-available fallback. Must be in :data:`SUPPORTED_LOCALES`.
FALLBACK_LOCALE = "en"


class LocaleMetadata(BaseModel):
    """Display metadata for a single supported locale.

    Surfaced via the unauth ``/api/i18n/locales`` catalog so the
    login page (and any other pre-auth surface) can render a
    locale picker without hardcoding the supported set or the
    display strings. Keeping this server-side means a future
    addition to :data:`SUPPORTED_LOCALES` flows through to every
    consumer with no client-side change."""

    code: str = Field(description="BCP-47 tag, canonical form (e.g. 'pt-BR').")
    native_name: str = Field(description="Locale name in its own language.")
    english_name: str = Field(description="Locale name in English.")
    rtl: bool = Field(default=False, description="True for right-to-left scripts.")


# Per-locale display metadata. Keys MUST be a subset of
# :data:`SUPPORTED_LOCALES` (asserted in tests). Native names use
# the canonical capitalization the language prefers ("Português",
# "Français") — these strings are user-facing in the locale
# picker and are not strings we own translations for.
_LOCALE_METADATA: dict[str, "LocaleMetadata"] = {}


def _build_locale_metadata() -> dict[str, "LocaleMetadata"]:
    return {
        "en": LocaleMetadata(
            code="en",
            native_name="English",
            english_name="English",
        ),
        "es": LocaleMetadata(
            code="es",
            native_name="Español",
            english_name="Spanish",
        ),
        "pt-BR": LocaleMetadata(
            code="pt-BR",
            native_name="Português (Brasil)",
            english_name="Portuguese (Brazil)",
        ),
        "fr": LocaleMetadata(
            code="fr",
            native_name="Français",
            english_name="French",
        ),
        "ru": LocaleMetadata(
            code="ru",
            native_name="Русский",
            english_name="Russian",
        ),
        "zh-CN": LocaleMetadata(
            code="zh-CN",
            native_name="简体中文",
            english_name="Chinese (Simplified)",
        ),
        "zh-TW": LocaleMetadata(
            code="zh-TW",
            native_name="繁體中文",
            english_name="Chinese (Traditional)",
        ),
    }


def list_locale_catalog() -> list["LocaleMetadata"]:
    """Return the supported-locale metadata sorted by english
    name. Pure function — no DB, no tenant scope, no auth.

    The unauth ``/api/i18n/locales`` endpoint serves this; the
    login page locale picker consumes it. Sorting by english
    name keeps the response deterministic for cache headers +
    reviewer diffs."""
    if not _LOCALE_METADATA:
        _LOCALE_METADATA.update(_build_locale_metadata())
    return sorted(
        _LOCALE_METADATA.values(),
        key=lambda m: m.english_name,
    )


class InvalidLocaleError(ValueError):
    """Raised when a locale value isn't in :data:`SUPPORTED_LOCALES`
    or doesn't match the BCP-47 shape. Endpoint maps to 422."""


class LocaleAccessDeniedError(PermissionError):
    """Raised when the caller is authenticated but not permitted
    to write locale preferences (e.g. soft-deactivated user).
    Endpoint maps to 403 — distinct from 404 (LookupError) so an
    inactive user gets the right status code instead of "user
    not found"."""


def canonicalize_locale(value: str) -> str:
    """Return the canonical BCP-47 form of a locale tag. Pure
    function; raises :class:`InvalidLocaleError` on bad shape.

    Canonicalization:
      - lang subtag → lowercase
      - script subtag → titlecase (e.g. ``Hans``)
      - region subtag → uppercase
      - separators → ``-`` (not ``_``)

    NOT a membership check — see :func:`_validate_locale` for
    the allowlist gate."""
    if not isinstance(value, str):
        raise InvalidLocaleError(f"locale must be a string; got {type(value).__name__}")
    cleaned = value.strip().replace("_", "-")
    if not cleaned:
        raise InvalidLocaleError("locale must not be empty")
    parts = cleaned.split("-")
    canonical_parts: list[str] = [parts[0].lower()]
    for part in parts[1:]:
        if len(part) == 4 and part.isalpha():
            # script subtag: titlecase
            canonical_parts.append(part.title())
        else:
            # region (alpha-2 or digit-3) or extension: uppercase
            canonical_parts.append(part.upper())
    canonical = "-".join(canonical_parts)
    if not _BCP47_RE.match(canonical):
        raise InvalidLocaleError(
            f"locale {value!r} is not a valid BCP-47 language tag "
            "(expected e.g. 'en', 'en-US', 'pt-BR')"
        )
    return canonical


class LocalePreference(BaseModel):
    """User-side locale preference. ``None`` means "no preference,
    fall back to tenant default"."""

    locale_preference: Optional[str] = Field(
        default=None,
        description=(
            "User-chosen locale (BCP-47, e.g. 'en' or 'en-US'). "
            "Must be in SUPPORTED_LOCALES. Null clears and falls "
            "back to the tenant default."
        ),
    )

    @field_validator("locale_preference", mode="before")
    @classmethod
    def _validate_locale(cls, value: Optional[str]) -> Optional[str]:
        # mode="before" + explicit isinstance(str) guard mirrors
        # the theme validator so a future JSON body that
        # sends ``0`` / ``True`` / a list can't bypass the
        # allowlist via Pydantic's lax-mode coercion.
        if value is None:
            return None
        if not isinstance(value, str):
            raise InvalidLocaleError(
                f"locale_preference must be a string; got {type(value).__name__}"
            )
        canonical = canonicalize_locale(value)
        if canonical not in SUPPORTED_LOCALES:
            raise InvalidLocaleError(
                f"locale_preference {value!r} (canonical {canonical!r}) "
                f"is not in the supported set {sorted(SUPPORTED_LOCALES)}"
            )
        return canonical


def get_user_locale(session: Session, *, user_id: uuid.UUID) -> LocalePreference:
    """Return the user's stored locale preference. Empty
    :class:`LocalePreference` (``locale_preference=None``) when
    unset or when the stored value is no longer supported (a
    locale that was once allowed and later removed from
    :data:`SUPPORTED_LOCALES`; logged at WARNING)."""
    return read_user_pref(
        session,
        user_id=user_id,
        column="locale_preference",
        allowlist=SUPPORTED_LOCALES,
        empty=LocalePreference(),
        populated=lambda raw: LocalePreference(locale_preference=raw),
        label="locale",
    )


def get_tenant_default_locale(session: Session, *, tenant_id: uuid.UUID | None) -> str:
    """Resolve a tenant's supported default locale, falling back to English."""
    if tenant_id is None:
        return FALLBACK_LOCALE
    from backend.modules.tenants.branding import get_branding

    locale = get_branding(session, tenant_id=tenant_id).default_locale
    return locale if locale in SUPPORTED_LOCALES else FALLBACK_LOCALE


def get_effective_user_locale(session: Session, *, user: User) -> str:
    """Resolve user preference -> tenant default -> English."""
    if user.locale_preference in SUPPORTED_LOCALES:
        return user.locale_preference
    return get_tenant_default_locale(session, tenant_id=user.tenant_id)


def set_user_locale(
    session: Session,
    *,
    user_id: uuid.UUID,
    pref: LocalePreference,
) -> User:
    """Persist a locale preference. Pass ``LocalePreference()``
    (``locale_preference=None``) to CLEAR. Raises
    :class:`LocaleAccessDeniedError` (403) when the user is
    soft-deactivated; :class:`LookupError` (404) when missing."""
    return write_user_pref(
        session,
        user_id=user_id,
        column="locale_preference",
        value=pref.locale_preference,
        access_denied_cls=LocaleAccessDeniedError,
    )


__all__ = [
    "FALLBACK_LOCALE",
    "InvalidLocaleError",
    "LocaleAccessDeniedError",
    "LocaleMetadata",
    "LocalePreference",
    "SUPPORTED_LOCALES",
    "canonicalize_locale",
    "get_user_locale",
    "get_effective_user_locale",
    "get_tenant_default_locale",
    "list_locale_catalog",
    "set_user_locale",
]
