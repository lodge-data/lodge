"""Per-tenant authlib OAuth client cache."""

from __future__ import annotations

import threading
import uuid

from authlib.integrations.starlette_client import OAuth

from backend.models.tenants.oidc_configs import TenantOidcConfig

from .secrets import decrypt_client_secret

_cache: dict[str, OAuth] = {}
_tenant_to_cfg: dict[str, str] = {}
_cache_lock = threading.Lock()


def get_tenant_oauth(config: TenantOidcConfig) -> OAuth:
    """Return or create a cached OAuth instance for ``config``."""
    key = str(config.id)
    if key in _cache:
        return _cache[key]
    with _cache_lock:
        if key in _cache:
            return _cache[key]
        instance = OAuth()
        instance.register(
            name="oidc",
            client_id=config.client_id,
            client_secret=decrypt_client_secret(config.client_secret_encrypted),
            server_metadata_url=(
                f"{config.provider_url.rstrip('/')}/.well-known/openid-configuration"
            ),
            client_kwargs={"scope": config.scopes},
        )
        _cache[key] = instance
        _tenant_to_cfg[str(config.tenant_id)] = key
    return _cache[key]


def invalidate_tenant_oauth_cache(tenant_id: uuid.UUID) -> None:
    """Remove the cached OAuth client for ``tenant_id``."""
    with _cache_lock:
        config_key = _tenant_to_cfg.pop(str(tenant_id), None)
        if config_key is not None:
            _cache.pop(config_key, None)


def _invalidate_by_config_id(config_id: uuid.UUID) -> None:
    key = str(config_id)
    with _cache_lock:
        _cache.pop(key, None)
        stale_tenants = [tid for tid, cid in _tenant_to_cfg.items() if cid == key]
        for tid in stale_tenants:
            _tenant_to_cfg.pop(tid, None)
