"""Global OIDC OAuth client registration."""

import logging

from authlib.integrations.starlette_client import OAuth

from backend.config import settings
from backend.enterprise.entitlements import oidc_available

logger = logging.getLogger(__name__)

oauth = OAuth()


def configure_oidc() -> None:
    """Register the OIDC provider with authlib. Call once at startup."""
    if not oidc_available():
        return
    oauth.register(
        name="oidc",
        client_id=settings.oidc_client_id,
        client_secret=settings.oidc_client_secret,
        server_metadata_url=(
            f"{settings.oidc_provider_url.rstrip('/')}/.well-known/openid-configuration"
        ),
        client_kwargs={"scope": settings.oidc_scopes},
    )
    logger.info("OIDC provider registered: %s", settings.oidc_provider_url)
