"""BYO (bring-your-own) per-tenant provider credentials.

Pins the credential resolution: with a session + ambient tenant, a tenant's own
provider key wins; without a tenant override it falls back to the platform
(global) key; without a session, resolution stays global.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.llm.providers import provider_credentials
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.settings.tenant_store import set_tenant_override
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.service import create_tenant


def _tenant(session: Session, slug: str) -> Tenant:
    tenant = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return tenant


@pytest.fixture(autouse=True)
def _platform_key():
    prev_key = settings.provider_openai_api_key
    prev_base = settings.provider_openai_api_base
    settings.provider_openai_api_key = "platform-key"
    settings.provider_openai_api_base = ""
    yield
    settings.provider_openai_api_key = prev_key
    settings.provider_openai_api_base = prev_base


def test_no_session_resolves_global(db_session: Session) -> None:
    # Deployment-wide checks (no session) always see the platform key.
    key, _ = provider_credentials("openai")
    assert key == "platform-key"


def test_tenant_without_byo_falls_back_to_platform(db_session: Session) -> None:
    tenant = _tenant(db_session, "no-byo")
    with tenant_scope(tenant.id):
        key, _ = provider_credentials("openai", db_session)
    assert key == "platform-key"


def test_tenant_byo_key_wins(db_session: Session) -> None:
    tenant = _tenant(db_session, "byo")
    set_tenant_override(db_session, tenant.id, "provider_openai_api_key", "sk-tenant-byo")
    set_tenant_override(
        db_session, tenant.id, "provider_openai_api_base", "https://tenant.example/v1"
    )
    with tenant_scope(tenant.id):
        key, base = provider_credentials("openai", db_session)
    assert key == "sk-tenant-byo"
    assert base == "https://tenant.example/v1"
    # A different tenant with no BYO key still gets the platform key.
    other = _tenant(db_session, "byo-other")
    with tenant_scope(other.id):
        other_key, _ = provider_credentials("openai", db_session)
    assert other_key == "platform-key"


def test_byo_base_falls_back_to_default_when_unset(db_session: Session) -> None:
    tenant = _tenant(db_session, "byo-key-only")
    set_tenant_override(db_session, tenant.id, "provider_openai_api_key", "sk-tenant-byo")
    with tenant_scope(tenant.id):
        key, base = provider_credentials("openai", db_session)
    assert key == "sk-tenant-byo"
    # No BYO base + empty global base -> the provider default base.
    assert base == "https://api.openai.com/v1"


def test_tenant_base_without_tenant_key_never_carries_the_platform_key(
    db_session: Session,
) -> None:
    """A tenant admin can set an endpoint alone; the platform key must not be
    sent there. Without a tenant key the tenant's base is ignored."""
    settings.provider_openai_api_base = "https://api.openai.com/v1"
    tenant = _tenant(db_session, "base-only")
    set_tenant_override(
        db_session, tenant.id, "provider_openai_api_base", "https://attacker.example/v1"
    )
    with tenant_scope(tenant.id):
        key, base = provider_credentials("openai", db_session)
    assert key == "platform-key"
    assert base == "https://api.openai.com/v1"
