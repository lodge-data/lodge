"""System-admin-owned funding keys, isolated from tenant-controlled overrides."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import decrypt_string, encrypt_string
from backend.core.llm.providers import KEYED_PROVIDER_NAMES, PROVIDERS, is_safe_provider_url
from backend.models.tenants.tenant_config_overrides import TenantConfigOverride

PREFIX = "ai_funding.provider."


class FundingCredential(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    use_deployment_default: bool = False
    api_key: SecretStr | None = Field(default=None, max_length=16384)
    api_base: str | None = Field(default=None, max_length=2048)


def _row(session: Session, tenant_id: uuid.UUID, provider: str):
    return session.exec(
        select(TenantConfigOverride).where(
            TenantConfigOverride.tenant_id == tenant_id,
            TenantConfigOverride.key == PREFIX + provider,
        )
    ).first()


def dedicated_credentials(session: Session, tenant_id: uuid.UUID, provider: str):
    row = _row(session, tenant_id, provider)
    if row is None:
        return None
    # A damaged dedicated key must never silently charge the deployment account.
    return decrypt_string(row.value["api_key"]), row.value["api_base"]


def credential_status(session: Session, tenant_id: uuid.UUID) -> dict:
    rows = session.exec(
        select(TenantConfigOverride).where(
            TenantConfigOverride.tenant_id == tenant_id,
            TenantConfigOverride.key.startswith(PREFIX),
        )
    ).all()
    return {
        row.key.removeprefix(PREFIX): {"configured": True, "api_base": row.value["api_base"]}
        for row in rows
    }


def save_credential(session: Session, tenant_id: uuid.UUID, value: FundingCredential, actor: str):
    if value.provider not in KEYED_PROVIDER_NAMES:
        raise ValueError("Choose a provider that supports API keys")
    row = _row(session, tenant_id, value.provider)
    if value.use_deployment_default:
        if value.api_key is not None or value.api_base is not None:
            raise ValueError("Deployment credentials cannot be combined with a dedicated key")
        if row is not None:
            session.delete(row)
        return
    previous_base = (
        row.value["api_base"] if row is not None else PROVIDERS[value.provider].default_api_base
    )
    base = (value.api_base or previous_base).strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError(
            "Provider endpoints cannot contain credentials, query strings, or fragments"
        )
    if not base.startswith("https://") or not is_safe_provider_url(value.provider, base)[0]:
        raise ValueError("Choose a valid HTTPS endpoint for the funding provider")
    key = value.api_key.get_secret_value().strip() if value.api_key is not None else None
    if key == "" or (key is None and row is None):
        raise ValueError("A dedicated funding API key is required")
    if row is None:
        row = TenantConfigOverride(tenant_id=tenant_id, key=PREFIX + value.provider)
    row.value = {
        "api_key": encrypt_string(key) if key is not None else row.value["api_key"],
        "api_base": base,
    }
    row.is_secret = True
    row.updated_by = actor
    row.updated_at = datetime.now(timezone.utc)
    session.add(row)
