"""Installation link for the exact GitHub App used to authorize an account."""

import re
import uuid

from backend.config import settings
from backend.core.connectors.oauth.catalog_apps import GITHUB_OAUTH
from backend.core.connectors.oauth.providers import tenant_client_credentials


def github_installation_url(tenant_id: uuid.UUID | None) -> str | None:
    if tenant_id is not None and tenant_client_credentials(GITHUB_OAUTH, tenant_id):
        from backend.core.db.session import get_session
        from backend.modules.tenants.secrets import get_secret

        with get_session() as session:
            slug = get_secret(session, tenant_id=tenant_id, key="oauth.github.app_slug")
    else:
        from backend.core.connectors.oauth.platform_apps import platform_app_credentials

        platform_client = platform_app_credentials(GITHUB_OAUTH.tenant_secret_namespace)
        slug = platform_client.get("app_slug") if platform_client else settings.github_app_slug
    if not slug or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", slug) is None:
        return None
    return f"https://github.com/apps/{slug}/installations/new"
