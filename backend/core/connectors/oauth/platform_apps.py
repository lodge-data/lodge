"""Shared OAuth credentials, read fresh across API and worker processes."""

from sqlmodel import select

from backend.core.connectors.security.crypto import decrypt_credentials
from backend.core.db.session import get_control_session
from backend.models.connectors.oauth_apps import PlatformOAuthApp


def platform_app_credentials(namespace: str | None) -> dict[str, str] | None:
    if not namespace:
        return None
    with get_control_session() as session:
        app = session.exec(
            select(PlatformOAuthApp).where(PlatformOAuthApp.namespace == namespace)
        ).first()
        return decrypt_credentials(app.credentials_encrypted) if app else None
