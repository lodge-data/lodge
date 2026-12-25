"""Enterprise authentication wiring."""

from __future__ import annotations

import logging
from collections.abc import Callable

from sqlmodel import Session

from backend.config import settings
from backend.core.auth.base import AuthProvider
from backend.core.auth.local import LocalAuthProvider
from backend.enterprise.api.oidc import set_oidc_provider
from backend.enterprise.auth.oidc import OIDCAuthProvider, configure_oidc
from backend.enterprise.entitlements import oidc_available, saml_available


def configure_enterprise_auth_provider(
    *,
    session_factory: Callable[[], Session],
    logger: logging.Logger,
) -> AuthProvider:
    """Return the runtime auth provider after private entitlement gates.

    Core keeps the local-password provider. SSO providers are private-layer
    integrations because they depend on deployment add-ons, tenant identity
    policy, and customer IdP configuration.
    """
    if saml_available():
        logger.info("SAML auth enabled (idp=%s)", settings.saml_idp_entity_id)
    elif settings.saml_enabled:
        logger.warning("SAML configured but disabled by deployment entitlement")

    if oidc_available():
        configure_oidc()
        provider = OIDCAuthProvider(session_factory=session_factory)
        set_oidc_provider(provider)
        logger.info("OIDC auth enabled")
        return provider

    if settings.oidc_enabled:
        logger.warning("OIDC configured but disabled by deployment entitlement")
    logger.info("Local auth enabled")
    return LocalAuthProvider(session_factory=session_factory)


__all__ = ["configure_enterprise_auth_provider"]
