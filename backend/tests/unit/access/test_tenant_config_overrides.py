"""Per-tenant config override store + resolver.

Pins the foundation layer: a tenant override wins over the global default,
secrets are encrypted at rest and masked in listings, clearing reverts to the
global value, and non-per-tenant keys are refused.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.settings.tenant_store import (
    SECRET_SET_SENTINEL,
    clear_tenant_override,
    get_tenant_override,
    list_tenant_overrides,
    resolve_setting,
    set_tenant_override,
)
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.service import create_tenant


def _tenant(session: Session, slug: str) -> Tenant:
    tenant = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return tenant


def test_resolve_falls_back_to_global_without_override(db_session: Session) -> None:
    tenant = _tenant(db_session, "fallback")
    settings.agent_model = "global-model"
    assert resolve_setting(db_session, "agent_model", tenant.id) == "global-model"


def test_tenant_override_wins_over_global(db_session: Session) -> None:
    tenant = _tenant(db_session, "override")
    settings.agent_model = "global-model"
    set_tenant_override(db_session, tenant.id, "agent_model", "tenant-model")

    assert get_tenant_override(db_session, tenant.id, "agent_model") == "tenant-model"
    assert resolve_setting(db_session, "agent_model", tenant.id) == "tenant-model"
    # A different tenant with no override still resolves to the global value.
    other = _tenant(db_session, "other")
    assert resolve_setting(db_session, "agent_model", other.id) == "global-model"


def test_clear_reverts_to_global(db_session: Session) -> None:
    tenant = _tenant(db_session, "clear")
    settings.agent_model = "global-model"
    set_tenant_override(db_session, tenant.id, "agent_model", "tenant-model")
    assert clear_tenant_override(db_session, tenant.id, "agent_model") is True
    assert get_tenant_override(db_session, tenant.id, "agent_model") is None
    assert resolve_setting(db_session, "agent_model", tenant.id) == "global-model"
    # Clearing an unset key is a no-op, not an error.
    assert clear_tenant_override(db_session, tenant.id, "agent_model") is False


def test_secret_key_encrypted_at_rest_and_masked_in_listing(db_session: Session) -> None:
    tenant = _tenant(db_session, "secret")
    set_tenant_override(
        db_session, tenant.id, "provider_openai_api_key", "sk-tenant-secret"
    )

    # Round-trips in plaintext through the accessor...
    assert (
        get_tenant_override(db_session, tenant.id, "provider_openai_api_key")
        == "sk-tenant-secret"
    )
    # ...but the raw stored value is ciphertext, not the plaintext.
    from backend.core.settings.tenant_store import _row

    row = _row(db_session, tenant.id, "provider_openai_api_key")
    assert row is not None and row.is_secret is True
    assert row.value != "sk-tenant-secret"
    # Listing masks the secret rather than returning it.
    listed = list_tenant_overrides(db_session, tenant.id)
    assert listed["provider_openai_api_key"] == SECRET_SET_SENTINEL


def test_non_per_tenant_key_is_rejected_and_resolves_global(db_session: Session) -> None:
    tenant = _tenant(db_session, "global-only")
    # object_storage_backend is deployment infra, never per tenant.
    with pytest.raises(ValueError):
        set_tenant_override(db_session, tenant.id, "object_storage_backend", "s3")
    # Even with a tenant scope, a non-per-tenant key resolves to the global value.
    settings.object_storage_backend = "local"
    assert resolve_setting(db_session, "object_storage_backend", tenant.id) == "local"


def test_coercion_applies_to_non_secret_values(db_session: Session) -> None:
    tenant = _tenant(db_session, "coerce")
    # extraction_default_concurrency is typed int; a string coerces.
    set_tenant_override(db_session, tenant.id, "extraction_default_concurrency", "7")
    assert resolve_setting(db_session, "extraction_default_concurrency", tenant.id) == 7
