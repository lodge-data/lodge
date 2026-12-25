"""Typed tenant settings + feature flags.

The tenants table originally stored a free-form ``settings_json``
JSONB column. The admin UI surfaces the ``description`` key as a
top-level field. This module introduces a typed shape that
validates every other key:

* **Quotas** — ``max_users`` / ``max_projects`` / ``max_storage_gb``
  (None = unlimited).
* **Feature flags** — ``feature_flags`` is a string→bool dict so a
  flag can be enabled per-tenant without a code-deploy. Unknown
  keys in ``feature_flags`` validate (boolean values), and the
  flag-name regex prevents injection / typos / structurally
  malformed keys.

**The reader is the contract.** :func:`parse_settings` runs
:class:`TenantSettings.model_validate` on every read; a tenant
row whose JSONB has been hand-edited or migrated from a stale
schema fails LOUDLY at the read boundary rather than silently
mis-typing a downstream comparison. The fail-soft helpers
:func:`is_feature_enabled` and :func:`get_tenant_quota` log a
WARNING and fall back to a documented default for runtime
gating, so a corrupted row can't take the codebase down.

Feature-flag + quota lookups are defensive: when the tenant is
unknown / soft-deleted / has no setting for the key, the helpers
return the documented default (``False`` for flags; ``None`` for
quotas) rather than raising. Tenant-scoping enforcement is
incremental; callers gate on the lookup result, never on the
absence of an exception.
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator
from sqlmodel import Session

from backend.core.connectors.security.policy import ConnectorPolicy
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.policy import (
    AIFundingPolicy,
    BillingPolicy,
    ResourcePolicy,
    SMSFundingPolicy,
    refuse_unenforceable_realtime_limits,
)

logger = logging.getLogger(__name__)

_QUOTA_KEYS = frozenset(
    {
        "max_users",
        "max_projects",
        "max_storage_gb",
    }
)
_DEFAULT_QUOTA_SETTING_NAMES: dict[str, str] = {
    "max_users": "default_max_users",
    "max_projects": "default_max_projects",
    "max_storage_gb": "default_max_storage_gb",
}


# Flag names: lowercase, dot-separated segments. Each segment
# starts with ``[a-z]``, allows ``[a-z0-9_]`` interior, and must
# end with ``[a-z0-9]``. Trailing/leading underscores or dots are
# rejected because a downstream caller that does ``flag.split(".")``
# on a trailing-dot name would silently produce an empty trailing
# segment, and ``[a-z][a-z0-9_]*_`` would look like a typo. Single
# alphanumeric characters (``"a"``) are accepted via the optional
# tail group. Total length is enforced separately by
# ``_validate_feature_flags`` (so a 10K-char attack against the
# regex's backtracker never reaches it).
_FLAG_NAME_RE = re.compile(r"^[a-z](?:[a-z0-9_]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9_]*[a-z0-9])?)*$")
_MAX_FLAG_NAME_LENGTH = 64
_MAX_FEATURE_FLAGS = 200


class TenantSettingsError(Exception):
    """Raised by :func:`update_settings` on a settings write that
    fails validation. Distinct from :class:`pydantic.ValidationError`
    so callers can catch settings-specific failures without
    accidentally swallowing pydantic noise from elsewhere."""


class TenantSettings(BaseModel):
    """Typed view of ``Tenant.settings_json``.

    All fields default such that an empty settings dict round-trips
    to an empty TenantSettings — the typed model is additive over
    the legacy free-form storage.
    """

    model_config = ConfigDict(extra="forbid")

    description: Optional[str] = Field(default=None, max_length=2048)
    connector_policy: Optional[ConnectorPolicy] = None

    # Quotas. None = unlimited. Zero is allowed (and means "no
    # capacity") because operators legitimately want to drain a
    # tenant down without deleting it (suspended-but-billed or a
    # "frozen" provisioning state).
    max_users: Optional[int] = Field(default=None, ge=0)
    max_projects: Optional[int] = Field(default=None, ge=0)
    max_storage_gb: Optional[int] = Field(default=None, ge=0)

    ai_funding: Optional[AIFundingPolicy] = None
    sms_funding: Optional[SMSFundingPolicy] = None
    resources: Optional[ResourcePolicy] = None
    billing: Optional[BillingPolicy] = None

    # Monthly LLM spend cap for this tenant, in USD. None = fall back to the
    # deployment default (``max_monthly_cost_usd_per_tenant``); 0 = frozen (no
    # LLM spend allowed), mirroring the None/0 semantics of the count quotas.
    max_monthly_cost_usd: Optional[float] = Field(default=None, ge=0)

    # Commercial tier and included generative allowance. The usage value is
    # not stored here: it is derived from the existing append-only
    # ``usage_events`` ledger. These fields only describe the policy applied to
    # that ledger and the exact provider/model the tenant is permitted to use.
    plan_tier: Optional[Literal["free", "business", "enterprise"]] = None
    included_llm_tokens: Optional[int] = Field(default=None, ge=1)
    included_agent_provider: Optional[Literal["openai", "chatgpt_codex"]] = None
    included_agent_model: Optional[str] = Field(default=None, min_length=1, max_length=256)

    # ``StrictBool`` rejects ``"true"`` / ``"false"`` / ``1`` / ``0``
    # — flag values must be a real Python bool. Pydantic v2's
    # default lax coercion would silently flip the string ``"false"``
    # to ``True``, which inverts the operator's intent for any flag
    # that gates a destructive operation.
    feature_flags: dict[str, StrictBool] = Field(default_factory=dict)

    # Branding overrides land here under the ``"branding"`` key.
    # The branding subsystem owns its own pydantic
    # validation in ``backend.modules.tenants.branding``; this
    # field is intentionally permissive so quota / feature-flag
    # readers don't reject a row that has branding set.
    # ``extra="forbid"`` would otherwise raise ValidationError
    # the moment branding lands, silently degrading every quota
    # check to default_on_error.
    branding: Optional[dict[str, Any]] = Field(default=None)

    @field_validator("feature_flags")
    @classmethod
    def _validate_feature_flags(cls, value: dict[str, bool]) -> dict[str, bool]:
        # Pydantic already validates the dict shape (str → bool).
        # We ALSO validate every key against the flag-name regex so
        # an admin can't set a flag named ``"; DROP TABLE"`` and
        # have it round-trip into log lines / audit events / a
        # future SQL query that interpolates flag names.
        #
        # Total dict size is capped to bound the JSONB write —
        # without this an admin (or compromised admin token) could
        # POST a 10K-flag payload that's hundreds of KB of JSONB
        # per tenant row. ``_MAX_FEATURE_FLAGS`` is conservative
        # (real operator use cases land in the dozens, not
        # hundreds).
        if len(value) > _MAX_FEATURE_FLAGS:
            raise ValueError(f"too many feature flags ({len(value)} > {_MAX_FEATURE_FLAGS} max)")
        for key in value:
            if (
                not isinstance(key, str)
                or len(key) > _MAX_FLAG_NAME_LENGTH
                or not _FLAG_NAME_RE.fullmatch(key)
            ):
                raise ValueError(
                    f"feature flag name {key!r} is invalid; must match "
                    f"{_FLAG_NAME_RE.pattern} (1-{_MAX_FLAG_NAME_LENGTH} chars)"
                )
        return value

    @field_validator("description")
    @classmethod
    def _trim_description(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed if trimmed else None


def parse_settings(raw: Optional[dict[str, Any]]) -> TenantSettings:
    """Strict parse: ``raw`` must validate against TenantSettings.

    Empty / missing JSONB → empty TenantSettings (every field at
    its default). Unknown keys → ``ValidationError``. Use this in
    every read path so callers compare against a typed shape.
    """
    if not raw:
        return TenantSettings()
    return TenantSettings.model_validate(raw)


def serialize_settings(settings: TenantSettings) -> dict[str, Any]:
    """Round-trip a TenantSettings to the JSONB shape stored in
    ``Tenant.settings_json``.

    Drops fields at their default so a tenant with no quotas /
    flags / description stores ``{}`` — keeps the JSONB compact
    and avoids the row's payload growing for tenants that never
    customize anything. ``feature_flags`` is dropped only when
    truly empty; an explicit ``{"some_flag": False}`` is preserved
    so the disabled state is durable across re-reads (someone may
    have flipped a default-true flag off).
    """
    data = settings.model_dump(exclude_none=True)
    if data.get("feature_flags") == {}:
        data.pop("feature_flags")
    return data


def stored_resource_policy(raw_settings: Optional[dict[str, Any]]) -> ResourcePolicy | None:
    """The resource policy a stored settings row holds, or None.

    Only a previously stored row can fail to validate (writes are validated);
    a caller replacing it judges the new policy on its own.
    """
    raw = (raw_settings or {}).get("resources")
    if not raw:
        return None
    try:
        return ResourcePolicy.model_validate(raw)
    except ValueError:
        return None


def update_settings(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    settings: TenantSettings,
) -> Tenant:
    """Persist a typed settings update against the tenant row.

    Caller owns the transaction (matches every other helper in
    this module). Returns the refreshed Tenant. Raises
    :class:`TenantSettingsError` if the tenant doesn't exist or
    is soft-deleted (consistent with the rest of the tenant
    service — soft-deleted rows are read-only).
    """
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        raise TenantSettingsError(f"Tenant {tenant_id} not found")
    refuse_unenforceable_realtime_limits(
        stored_resource_policy(tenant.settings_json), settings.resources
    )
    tenant.settings_json = serialize_settings(settings)
    session.add(tenant)
    session.flush()
    from backend.modules.metering.customer_ai import clear_customer_only_cache

    clear_customer_only_cache(tenant_id)
    return tenant


def is_feature_enabled(
    session: Session,
    tenant_id: Optional[uuid.UUID],
    flag: str,
    *,
    default: bool = False,
) -> bool:
    """Pure-function feature-flag lookup.

    Returns ``default`` when:

    * ``tenant_id`` is None — legacy single-tenant or a
      caller acting in unscoped admin mode. The codebase shouldn't
      gate behavior on a missing tenant unless explicitly designed
      for it.
    * The tenant doesn't exist or is soft-deleted.
    * ``flag`` is unset on the tenant.
    * The stored ``settings_json`` fails validation (logged at
      WARNING, treated as "unknown" so a corrupt row can't block
      reads).

    Never raises. Callers gate on the return value.
    """
    if tenant_id is None:
        return default
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        return default
    try:
        parsed = parse_settings(tenant.settings_json)
    except Exception:
        logger.warning(
            "Tenant %s has malformed settings_json; treating flag %r as default",
            tenant_id,
            flag,
        )
        return default
    return parsed.feature_flags.get(flag, default)


def get_tenant_quota(
    session: Session,
    tenant_id: Optional[uuid.UUID],
    key: str,
    *,
    default_on_error: Optional[int] = None,
) -> Optional[int]:
    """Pure-function quota lookup.

    ``key`` must be one of ``"max_users"``, ``"max_projects"``,
    ``"max_storage_gb"``. Returns the
    configured limit or ``None`` (= unlimited).

    **Fail-soft default = "unlimited" is intentional but
    consequential.** A corrupt ``settings_json`` row, a missing
    tenant, or an unknown key all degrade to ``default_on_error``
    (which itself defaults to ``None`` = unlimited) so a single
    bad row can't take down the codebase. Callers that gate
    *hard enforcement* on this return value (e.g. blocking user
    creation when over quota) should pass ``default_on_error=0``
    explicitly to fail SAFE — a corrupt row then reads as "no
    capacity" rather than "unlimited," which is the conservative
    posture for resource-limiting checks.

    Never raises.
    """
    if tenant_id is None or key not in _QUOTA_KEYS:
        return default_on_error
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        return default_on_error
    try:
        parsed = parse_settings(tenant.settings_json)
    except Exception:
        # ERROR not WARNING — a corrupt row that silently grants
        # unlimited capacity is the kind of operational issue that
        # should page someone, not just whisper into the log.
        logger.error(
            "Tenant %s has malformed settings_json; quota %r returning %r. "
            "Hand-edit or stale-schema migration likely; investigate.",
            tenant_id,
            key,
            default_on_error,
        )
        return default_on_error
    return getattr(parsed, key)


def get_effective_tenant_quota(
    session: Session,
    tenant_id: Optional[uuid.UUID],
    key: str,
    *,
    default_on_error: Optional[int] = None,
) -> Optional[int]:
    """Quota lookup with deployment-default fallback.

    Tenant ``settings_json`` remains the explicit override layer. If
    the tenant row exists, validates, and leaves ``key`` unset, the
    deployment default from ``backend.config.settings`` applies:
    ``LODGE_DEFAULT_MAX_USERS``, ``LODGE_DEFAULT_MAX_PROJECTS``,
    ``LODGE_DEFAULT_MAX_STORAGE_GB``, or
    ``LODGE_DEFAULT_MAX_NOTEBOOK_SESSIONS``.

    Corrupt rows and missing tenants return ``default_on_error`` so
    hard-enforcement callers can pass ``0`` and fail closed.
    """
    if tenant_id is None or key not in _QUOTA_KEYS:
        return default_on_error
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        return default_on_error
    try:
        parsed = parse_settings(tenant.settings_json)
    except Exception:
        logger.error(
            "Tenant %s has malformed settings_json; effective quota %r returning %r. "
            "Hand-edit or stale-schema migration likely; investigate.",
            tenant_id,
            key,
            default_on_error,
        )
        return default_on_error
    tenant_value = getattr(parsed, key)
    if tenant_value is not None:
        return tenant_value

    from backend.config import settings

    return getattr(settings, _DEFAULT_QUOTA_SETTING_NAMES[key])


def get_effective_tenant_llm_budget_usd(session: Session, tenant_id: Optional[uuid.UUID]) -> float:
    """Effective monthly LLM spend cap (USD) for a tenant. 0.0 = uncapped.

    Resolution: tenant ``max_monthly_cost_usd`` (settings_json) -> deployment
    default ``max_monthly_cost_usd_per_tenant`` -> 0.0. Fail-soft to the
    deployment default on a corrupt/missing row: a bad row must not silently
    grant unlimited spend, so it inherits whatever the deployment cap is.
    """
    from backend.config import settings

    deployment_default = float(getattr(settings, "max_monthly_cost_usd_per_tenant", 0.0) or 0.0)
    if tenant_id is None:
        return deployment_default
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        return deployment_default
    try:
        parsed = parse_settings(tenant.settings_json)
    except Exception:
        logger.error(
            "Tenant %s has malformed settings_json; LLM budget falling back to "
            "deployment default %.2f. Investigate.",
            tenant_id,
            deployment_default,
        )
        return deployment_default
    if parsed.max_monthly_cost_usd is not None:
        return float(parsed.max_monthly_cost_usd)
    return deployment_default


def get_tenant_included_llm_tokens(
    session: Session, tenant_id: Optional[uuid.UUID]
) -> Optional[int]:
    """Return the tenant's lifetime included-token allowance, if configured.

    Malformed plan settings fail closed with zero remaining allowance. The
    caller distinguishes ``None`` (no included-token plan) from ``0`` (plan
    metadata is corrupt and generative work must stop).
    """
    if tenant_id is None:
        return None
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        return None
    try:
        return parse_settings(tenant.settings_json).included_llm_tokens
    except Exception:
        logger.error(
            "Tenant %s has malformed settings_json; included LLM allowance failing closed",
            tenant_id,
        )
        return 0


def get_tenant_included_agent(
    session: Session, tenant_id: Optional[uuid.UUID]
) -> Optional[tuple[str, str]]:
    """Exact provider/model constraint for an included tenant plan."""
    if tenant_id is None:
        return None
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        return None
    try:
        parsed = parse_settings(tenant.settings_json)
    except Exception:
        logger.error(
            "Tenant %s has malformed settings_json; included agent resolution failing closed",
            tenant_id,
        )
        return ("", "")
    funding = parsed.ai_funding
    if funding is not None and funding.agent_model is not None:
        return funding.agent_model.provider, funding.agent_model.model
    if funding is not None and funding.included_models is not None:
        return None
    if parsed.included_agent_provider is None and parsed.included_agent_model is None:
        return None
    if parsed.included_agent_provider is None or parsed.included_agent_model is None:
        logger.error("Tenant %s has an incomplete included-agent constraint", tenant_id)
        return ("", "")
    return parsed.included_agent_provider, parsed.included_agent_model


__all__ = [
    "TenantSettings",
    "TenantSettingsError",
    "get_effective_tenant_llm_budget_usd",
    "get_effective_tenant_quota",
    "get_tenant_included_agent",
    "get_tenant_included_llm_tokens",
    "get_tenant_quota",
    "is_feature_enabled",
    "parse_settings",
    "serialize_settings",
    "update_settings",
]
