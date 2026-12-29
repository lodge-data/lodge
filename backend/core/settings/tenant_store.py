"""Per-tenant config overrides: the key registry, storage, and resolution.

Layered resolution for the subset of runtime settings that make sense per
tenant. A read resolves ``tenant override -> global default`` where the global
default is the process ``settings`` singleton (itself already layered as
``system_settings`` row -> env -> code default via ``core/settings/store.py``).

Scope model matches the admin auth boundary:
  * System admin sets the GLOBAL default (``core/settings/store.set_setting``)
    and may also write ANY tenant's override here.
  * Tenant admin writes ONLY their own tenant's override.

Read sites stay ambient: ``resolve_setting`` defaults the scope to the request's
tenant via ``get_tenant_id()``, so callers need no signature change and
background work with no tenant context resolves to the global value.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session, select

from backend.config import settings
from backend.core.connectors.security.crypto import decrypt_string, encrypt_string
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.settings.store import (
    MUTABLE_KEYS,
    SECRET_KEYS,
    coerce_setting,
    refresh_overrides_if_stale,
)
from backend.models.tenants.tenant_config_overrides import TenantConfigOverride

logger = logging.getLogger(__name__)

# The curated subset of MUTABLE_KEYS a tenant may override. Everything not
# listed here stays deployment-global (infra: object storage, backups, auth,
# scheduler crons, OpenSearch, ...). Types come from MUTABLE_KEYS (single
# source of truth) -- this is only a membership set, so coercion can never
# drift between the global and tenant layers.
PER_TENANT_KEYS: frozenset[str] = frozenset(
    {
        # Model choice for this tenant's agent/extraction work, plus the
        # output ceiling that has to track whichever model is chosen.
        "agent_model",
        "agent_max_output_tokens",
        # A customer-only tenant's embedding model, as ``provider:model`` from
        # ``customer_ai.CUSTOMER_EMBEDDING_MODELS``. Other tenants use the
        # deployment embedding model and their override is ignored.
        "openai_embedding_model",
        # Extraction throughput/behaviour (noisy-neighbour fairness per tenant).
        "auto_extract_entities",
        "extraction_chunk_size_tokens",
        "extraction_default_concurrency",
        "extraction_rate_limit_stop",
        # BYO provider credentials: a tenant may bring its own key/base, else
        # resolution falls back to the platform (global) provider key, except
        # for customer-only tenants, which never fall back. Secret keys are
        # encrypted at rest.
        "provider_openai_api_key",
        "provider_openai_api_base",
        "provider_anthropic_api_key",
        "provider_anthropic_api_base",
        "provider_google_ai_studio_api_key",
        "provider_google_ai_studio_api_base",
        "provider_xai_api_key",
        "provider_xai_api_base",
        "provider_mistral_api_key",
        "provider_mistral_api_base",
        "provider_deepseek_api_key",
        "provider_deepseek_api_base",
        "provider_minimax_api_key",
        "provider_minimax_api_base",
        "provider_openrouter_api_key",
        "provider_openrouter_api_base",
        "provider_azure_openai_api_key",
        "provider_azure_openai_api_base",
        "provider_custom_api_key",
        "provider_custom_api_base",
    }
)

# A per-tenant key must be a real, globally-defined mutable setting, or reads
# would resolve to a nonexistent global default. Fail at import, not runtime.
assert PER_TENANT_KEYS <= set(MUTABLE_KEYS), (
    f"PER_TENANT_KEYS not in MUTABLE_KEYS: {sorted(PER_TENANT_KEYS - set(MUTABLE_KEYS))}"
)

# Masked stand-in returned by list_tenant_overrides for secret keys, so an
# admin surface can show "configured" without ever re-reading the plaintext.
SECRET_SET_SENTINEL = "********"


def is_per_tenant_key(key: str) -> bool:
    return key in PER_TENANT_KEYS


def _row(session: Session, tenant_id: uuid.UUID, key: str) -> Optional[TenantConfigOverride]:
    return session.exec(
        select(TenantConfigOverride)
        .where(TenantConfigOverride.tenant_id == tenant_id)
        .where(TenantConfigOverride.key == key)
    ).first()


def get_tenant_override(session: Session, tenant_id: uuid.UUID, key: str) -> Any:
    """Return this tenant's override for ``key`` (decrypting secrets), or None.

    None means "no tenant override" -- the caller falls back to the global
    value. A secret whose ciphertext fails to decrypt also returns None so a
    corrupt row degrades to the platform default rather than breaking the call.
    """
    if key not in PER_TENANT_KEYS:
        return None
    row = _row(session, tenant_id, key)
    if row is None:
        return None
    if row.is_secret:
        if not row.value:
            return None
        try:
            plaintext = decrypt_string(str(row.value))
        except Exception:
            logger.exception("failed to decrypt tenant config override %s", key)
            return None
        return plaintext or None
    # Treat a blank override as "unset" so resolve_setting falls through to the
    # global default with a single `is not None` check.
    if row.value == "":
        return None
    return row.value


def set_tenant_override(
    session: Session,
    tenant_id: uuid.UUID,
    key: str,
    value: Any,
    updated_by: str | None = None,
    *,
    commit: bool = True,
) -> None:
    """Set (or replace) a tenant's override for ``key``.

    Secret keys are stored encrypted; non-secret keys are coerced to the
    registered type (same coercion as the global store). Pass ``commit=False``
    to write several overrides in one transaction; the caller commits.
    """
    if key not in PER_TENANT_KEYS:
        raise ValueError(f"Setting '{key}' is not overridable per tenant")
    is_secret = key in SECRET_KEYS
    if is_secret:
        stored: Any = encrypt_string(str(value)) if value else None
    else:
        stored = coerce_setting(key, value)

    row = _row(session, tenant_id, key)
    if row is None:
        row = TenantConfigOverride(
            tenant_id=tenant_id,
            key=key,
            value=stored,
            is_secret=is_secret,
            updated_by=updated_by,
        )
        session.add(row)
    else:
        row.value = stored
        row.is_secret = is_secret
        row.updated_by = updated_by
        row.updated_at = datetime.now(timezone.utc)
        session.add(row)
    if not commit:
        # The caller owns the transaction and reports what it connected.
        session.flush()
        return
    session.commit()
    provider = _connected_ai_provider(key, value)
    if provider is not None:
        from backend.modules.analytics import events

        events.ai_key_connected(tenant_id=tenant_id, provider=provider)


_PROVIDER_KEY = re.compile(r"provider_([a-z0-9_]+)_api_key")


def _connected_ai_provider(key: str, value: Any) -> str | None:
    """The provider a saved ``provider_<name>_api_key`` connects, if any."""

    match = _PROVIDER_KEY.fullmatch(key)
    return match.group(1) if match and value else None


def clear_tenant_override(
    session: Session, tenant_id: uuid.UUID, key: str, *, commit: bool = True
) -> bool:
    """Remove a tenant's override so reads fall back to the global default."""
    row = _row(session, tenant_id, key)
    if row is None:
        return False
    session.delete(row)
    if commit:
        session.commit()
    else:
        session.flush()
    return True


def list_tenant_overrides(session: Session, tenant_id: uuid.UUID) -> dict[str, Any]:
    """Every override set for a tenant. Secret values are masked, never returned."""
    rows = session.exec(
        select(TenantConfigOverride).where(TenantConfigOverride.tenant_id == tenant_id)
    ).all()
    out: dict[str, Any] = {}
    for row in rows:
        if row.key not in PER_TENANT_KEYS:
            continue
        out[row.key] = SECRET_SET_SENTINEL if row.is_secret else row.value
    return out


def resolve_setting(session: Session, key: str, tenant_id: uuid.UUID | None = None) -> Any:
    """Resolve a config value: tenant override -> global default.

    ``tenant_id`` defaults to the ambient request tenant. For a non-per-tenant
    key, or when there is no tenant scope (background work), this returns the
    global value straight from the ``settings`` singleton.
    """
    if key in PER_TENANT_KEYS:
        scope = tenant_id if tenant_id is not None else get_tenant_id()
        if scope is not None:
            override = get_tenant_override(session, scope, key)
            if override is not None:
                return override
    # The global default lives on the process singleton, which only learns
    # about another process's write by re-checking the table. Without this an
    # admin change applied to whichever worker served it and nowhere else.
    refresh_overrides_if_stale(session)
    return getattr(settings, key, None)
