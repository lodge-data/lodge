"""Provision the authentication assertion key using the schema owner's connection."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.config import settings
from backend.core.auth.db_assertions import assertion_key


def provision_auth_assertion_key(connection: Connection) -> None:
    if not connection.scalar(text("SELECT to_regclass('lodge_private.auth_assertion_key')")):
        return
    # Rotating auth credentials updates the verifier during normal owner role
    # provisioning. The derived key is a bound value, never function source.
    connection.execute(
        text(
            "INSERT INTO lodge_private.auth_assertion_key"
            "(singleton, key, oidc_issuer, saml_issuer) "
            "VALUES (true, :key, :oidc, :saml) ON CONFLICT (singleton) DO UPDATE SET "
            "key = EXCLUDED.key, oidc_issuer = EXCLUDED.oidc_issuer, "
            "saml_issuer = EXCLUDED.saml_issuer "
            "WHERE (auth_assertion_key.key, auth_assertion_key.oidc_issuer, "
            "auth_assertion_key.saml_issuer) IS DISTINCT FROM "
            "(EXCLUDED.key, EXCLUDED.oidc_issuer, EXCLUDED.saml_issuer)"
        ),
        {
            "key": assertion_key(settings.effective_auth_signing_key),
            "oidc": settings.oidc_provider_url if settings.oidc_enabled else None,
            "saml": settings.saml_idp_entity_id if settings.saml_enabled else None,
        },
    )


__all__ = ["provision_auth_assertion_key"]
