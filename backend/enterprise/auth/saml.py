"""
SAML 2.0 SP-initiated SSO authentication provider.

Flow:
  1. GET /auth/saml/login  -- build AuthnRequest, redirect to IdP SSO URL
  2. POST /auth/saml/acs   -- IdP POSTs SAMLResponse; validate assertion,
                             find/create user, issue JWT pair
  3. GET /auth/saml/metadata -- return SP metadata XML for IdP configuration

python3-saml is synchronous; endpoints that call this module use
ordinary ``def`` handlers or call these helpers directly from async
endpoints (all work is CPU-bound crypto, not I/O).
"""

import logging
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, select

import backend.core.auth.tokens as tokens
from backend.config import settings
from backend.models.access.users import User

logger = logging.getLogger(__name__)

# Default SAML attribute URNs.  These match the Settings defaults and are
# exported so tests can import them rather than repeating the string literals.
SAML_ATTR_EMAIL_OID = "urn:oid:0.9.2342.19200300.100.1.3"
SAML_ATTR_DISPLAY_NAME_OID = "urn:oid:2.16.840.1.113730.3.1.241"


def _strip_pem_headers(cert: str) -> str:
    """Return the raw base64 body of a PEM certificate.

    python3-saml expects the cert without -----BEGIN/END CERTIFICATE-----
    lines. Passing the full PEM is a common operator mistake; strip it
    so both forms work.
    """
    lines = [
        line.strip()
        for line in cert.splitlines()
        if line.strip() and not line.strip().startswith("-----")
    ]
    return "".join(lines)


def build_saml_settings(acs_url: str, metadata_url: str) -> dict:
    """Return the python3-saml settings dict for the current config.

    ``acs_url``      -- full URL the IdP will POST the assertion to.
    ``metadata_url`` -- full URL that serves the SP metadata XML.
    """
    sp: dict = {
        "entityId": settings.saml_sp_entity_id or metadata_url,
        "assertionConsumerService": {
            "url": acs_url,
            "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
        },
    }
    if settings.saml_sp_certificate:
        sp["x509cert"] = _strip_pem_headers(settings.saml_sp_certificate)
    if settings.saml_sp_private_key:
        sp["privateKey"] = settings.saml_sp_private_key.strip()

    idp: dict = {
        "entityId": settings.saml_idp_entity_id,
        "singleSignOnService": {
            "url": settings.saml_idp_sso_url,
            "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect",
        },
        "x509cert": _strip_pem_headers(settings.saml_idp_certificate),
    }

    return {
        "strict": True,
        "debug": settings.debug,
        "sp": sp,
        "idp": idp,
    }


def _build_request_dict(
    scheme: str,
    http_host: str,
    get_data: dict,
    post_data: dict,
) -> dict:
    """Build the request dict that python3-saml expects."""
    return {
        "https": "on" if scheme == "https" else "off",
        "http_host": http_host,
        # script_name must be "" when the app is mounted at the root path.
        # python3-saml appends it to http_host when reconstructing the
        # request URL for signature validation.  A non-root mount point
        # would require setting this to the subpath prefix.
        "script_name": "",
        "get_data": get_data,
        "post_data": post_data,
    }


def get_login_url(scheme: str, http_host: str, acs_url: str, metadata_url: str) -> str:
    """Return the IdP SSO URL with the encoded AuthnRequest."""
    from onelogin.saml2.auth import OneLogin_Saml2_Auth  # type: ignore[import-untyped]

    request_dict = _build_request_dict(scheme, http_host, {}, {})
    saml_settings = build_saml_settings(acs_url, metadata_url)
    auth = OneLogin_Saml2_Auth(request_dict, old_settings=saml_settings)
    return auth.login()


def get_sp_metadata(acs_url: str, metadata_url: str) -> tuple[str, list[str]]:
    """Return (metadata_xml, errors).

    ``errors`` is an empty list on success, a list of error strings on
    failure. The caller should surface errors rather than serving bad XML.
    """
    from onelogin.saml2.auth import OneLogin_Saml2_Auth  # type: ignore[import-untyped]

    request_dict = _build_request_dict("https", "localhost", {}, {})
    saml_settings = build_saml_settings(acs_url, metadata_url)
    auth = OneLogin_Saml2_Auth(request_dict, old_settings=saml_settings)
    sp_settings = auth.get_settings()
    metadata = sp_settings.get_sp_metadata()
    errors = sp_settings.validate_metadata(metadata)
    return metadata, errors


def process_acs(
    scheme: str,
    http_host: str,
    post_data: dict,
    acs_url: str,
    metadata_url: str,
    session: Session,
) -> tokens.AuthToken:
    """Validate the SAML assertion and return an Lodge token pair.

    Raises ``ValueError`` with a human-readable message on any failure
    (invalid signature, expired assertion, disallowed domain, etc.) --
    the API layer maps this to HTTP 403.
    """
    from onelogin.saml2.auth import OneLogin_Saml2_Auth  # type: ignore[import-untyped]

    request_dict = _build_request_dict(scheme, http_host, {}, post_data)
    saml_settings = build_saml_settings(acs_url, metadata_url)
    auth = OneLogin_Saml2_Auth(request_dict, old_settings=saml_settings)

    auth.process_response()
    errors = auth.get_errors()
    if errors:
        # Log the detailed reason server-side only.  The ValueError message
        # below surfaces a generic string to the caller so internal details
        # (e.g. expected vs actual ACS URL, error codes) don't leak.
        reason = auth.get_last_error_reason() or ", ".join(errors)
        logger.warning("SAML ACS validation failed: %s", reason)
        raise ValueError("SAML assertion validation failed. Check server logs for details.")

    if not auth.is_authenticated():
        raise ValueError("SAML authentication failed: assertion not validated")

    # Extract email from the configured attribute, fall back to NameID.
    email = _get_first_attr(auth, settings.saml_attr_email)
    if not email:
        nameid = auth.get_nameid()
        if nameid and "@" in nameid:
            email = nameid
    if not email:
        raise ValueError(
            "SAML assertion did not contain an email address. "
            f"Checked attribute '{settings.saml_attr_email}' and NameID."
        )
    email = email.lower().strip()

    # Domain allowlist.
    if settings.saml_allowed_email_domains:
        domain = email.rsplit("@", 1)[1] if "@" in email else ""
        allowed = {d.strip().lower() for d in settings.saml_allowed_email_domains if d.strip()}
        if domain not in allowed:
            raise ValueError(f"Email domain '{domain}' is not permitted for this Lodge instance.")

    display_name = _get_first_attr(auth, settings.saml_attr_display_name) or email
    # Use NameID as the stable external identifier for the SAML identity.
    external_id = auth.get_nameid() or email

    return _find_or_create_user(
        session,
        email,
        display_name,
        external_id,
        verified_claims=dict(auth.get_attributes()),
    )


def _get_first_attr(auth, attr_name: str) -> Optional[str]:
    """Return the first value of a SAML attribute, or None."""
    try:
        values = auth.get_attribute(attr_name)
        if values:
            return str(values[0]).strip() or None
    except Exception as exc:
        logger.debug("SAML attribute '%s' lookup failed: %s", attr_name, exc)
    return None


def _find_or_create_user(
    session: Session,
    email: str,
    display_name: str,
    external_id: str,
    *,
    verified_claims: dict | None = None,
) -> tokens.AuthToken:
    """Mirror the OIDC find-or-create logic for SAML identities."""
    from sqlalchemy.exc import IntegrityError

    from backend.models.projects.projects import Project

    user = session.scalars(
        select(User).where(
            User.auth_provider == "saml",
            User.external_id == external_id,
        )
    ).first()

    if user is None:
        existing_by_email = session.scalars(select(User).where(User.email == email)).first()

        if existing_by_email is not None:
            if not existing_by_email.is_active:
                raise ValueError(f"User {email} is deactivated.")
            # Link the existing account to this SAML identity.
            existing_by_email.auth_provider = "saml"
            existing_by_email.external_id = external_id
            existing_by_email.display_name = display_name
            existing_by_email.updated_at = datetime.now(timezone.utc)
            session.add(existing_by_email)
            session.commit()
            session.refresh(existing_by_email)
            user = existing_by_email
            logger.info("Linked existing user %s to SAML (nameid=%s)", email, external_id)

        elif settings.saml_auto_create_users:
            user = User(
                email=email,
                display_name=display_name,
                auth_provider="saml",
                external_id=external_id,
                is_active=True,
                is_admin=False,
            )
            session.add(user)
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                raise ValueError(
                    f"User {email} is being provisioned by a concurrent sign-in. "
                    "Please retry in a moment."
                )
            project = Project(
                name="My Project",
                description="Default project",
                owner_id=user.id,
            )
            session.add(project)
            session.commit()
            session.refresh(user)
            logger.info("Created SAML user %s (nameid=%s)", email, external_id)

        else:
            raise ValueError(
                f"User {email} is not provisioned and automatic user creation "
                "is disabled on this Lodge instance."
            )

    elif not user.is_active:
        raise ValueError(f"User {email} is deactivated.")

    else:
        if user.display_name != display_name:
            user.display_name = display_name
            user.updated_at = datetime.now(timezone.utc)
            session.add(user)
            session.commit()

    if verified_claims is not None:
        from backend.core.auth.verified_claims import record_issuer_verified_claims

        record_issuer_verified_claims(
            session,
            user.tenant_id,
            "user",
            str(user.id),
            issuer=settings.saml_idp_entity_id,
            subject=str(external_id),
            claims=verified_claims,
        )
        session.commit()
    return tokens.issue_token_pair(user)
