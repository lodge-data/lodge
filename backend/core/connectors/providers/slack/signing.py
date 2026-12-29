"""Prove that a request came from the Slack app a connection uses."""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid

from backend.config import settings
from backend.core.connectors.oauth.catalog_apps import SLACK_OAUTH

TOLERANCE_SECONDS = 300
SIGNING_SECRET_KEY = "oauth.slack.signing_secret"


def signing_secret(tenant_id: uuid.UUID | None) -> str | None:
    """The tenant's own Slack app's secret when it has an app, else the shared app's."""
    from backend.core.connectors.oauth.providers import tenant_client_credentials

    if tenant_id is not None and tenant_client_credentials(SLACK_OAUTH, tenant_id):
        from backend.core.db.session import get_control_session
        from backend.modules.tenants.secrets import get_secret

        with get_control_session() as session:
            return get_secret(session, tenant_id=tenant_id, key=SIGNING_SECRET_KEY)
    from backend.core.connectors.oauth.platform_apps import platform_app_credentials

    shared = platform_app_credentials(SLACK_OAUTH.tenant_secret_namespace)
    return (shared.get("signing_secret") if shared else settings.slack_signing_secret) or None


def valid_signature(
    secret: str | None, *, body: bytes, timestamp: str, signature: str, now: float | None = None
) -> bool:
    if not secret or not timestamp.isascii() or not timestamp.isdigit():
        return False
    if abs((now if now is not None else time.time()) - int(timestamp)) > TOLERANCE_SECONDS:
        return False
    expected = hmac.new(secret.encode(), b"v0:" + timestamp.encode() + b":" + body, hashlib.sha256)
    return hmac.compare_digest(f"v0={expected.hexdigest()}".encode(), signature.encode())


__all__ = ["SIGNING_SECRET_KEY", "signing_secret", "valid_signature"]
