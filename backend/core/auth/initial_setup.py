"""First-run instance setup and headless initial-admin bootstrap.

Creates the first deployment administrator, initial organization, and starter
project when a fresh Lodge database has zero user accounts. Serialized with a
Postgres transaction-scoped advisory lock so concurrent setup requests cannot
race and create multiple administrators.

The browser flow needs the setup code Lodge logs when it starts. The code proves
the visitor can read the server's log, which a client address cannot prove: in a
container every browser arrives from the network gateway, and behind a proxy the
whole internet looks local.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import uuid

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.auth.local import hash_password
from backend.core.auth.password_setup import validate_new_password
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import TENANT_SLUG_RE, Tenant

logger = logging.getLogger(__name__)

DEFAULT_ORGANIZATION_NAME = "My Organization"
DEFAULT_PROJECT_NAME = "Default Project"

# Arbitrary positive 64-bit key for pg_advisory_xact_lock during first-run setup.
_SETUP_ADVISORY_LOCK_KEY = 735_029_141_601
_NON_SLUG_CHARS = re.compile(r"[^a-z0-9]+")


class SetupError(ValueError):
    """Base error for first-run instance setup."""


class SetupAlreadyCompletedError(SetupError):
    """Raised when setup is attempted after at least one user already exists."""


class SetupCodeError(SetupError):
    """Raised when the setup code is missing or does not match this install's."""


class SetupValidationError(SetupError):
    """Raised when required setup inputs are missing or malformed."""


def instance_needs_setup(session: Session) -> bool:
    """Return True only when the database has zero user accounts."""
    return session.exec(select(User.id).limit(1)).first() is None


def setup_code() -> str:
    """This install's first-run setup code: 160 bits derived from the secret key.

    Deriving it means every API process and restart accepts the same code with
    nothing to store. It stops working when the first account exists.
    """
    digest = hmac.new(settings.secret_key.encode(), b"lodge/first-run-setup/v1", hashlib.sha256)
    return base64.b32encode(digest.digest()[:20]).decode().lower()


def require_setup_code(session: Session, code: str) -> None:
    """Refuse a setup request that is too late or does not carry the setup code."""
    if not instance_needs_setup(session):
        raise SetupAlreadyCompletedError("Instance setup has already been completed.")
    if not hmac.compare_digest(code.strip().lower().encode(), setup_code().encode()):
        raise SetupCodeError(
            "The setup code is missing or wrong. Use the setup link in the Lodge server log."
        )


def log_setup_link(session: Session) -> None:
    """Log the link that opens first-run setup, while the instance still needs it.

    The code sits in the URL fragment, which browsers never send, so it stays out
    of proxy logs and Referer headers.
    """
    if instance_needs_setup(session):
        origin = settings.frontend_url.strip().rstrip("/") or f"http://127.0.0.1:{settings.port}"
        logger.warning(
            "First-run setup: create the administrator account at %s/setup#code=%s",
            origin,
            setup_code(),
        )


def _normalize_email(raw_email: str) -> str:
    email = raw_email.strip().lower()
    if not email or len(email) > 320 or "@" not in email:
        raise SetupValidationError("Enter a valid email address.")
    local, _, domain = email.partition("@")
    if not local or not domain or "." not in domain or any(ch.isspace() for ch in email):
        raise SetupValidationError("Enter a valid email address.")
    return email


def _slugify_organization_name(name: str) -> str:
    slug = _NON_SLUG_CHARS.sub("-", name.strip().lower()).strip("-")[:63].strip("-")
    if not slug or not TENANT_SLUG_RE.match(slug):
        return "default"
    return slug


def _acquire_setup_lock(session: Session) -> None:
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        session.exec(  # type: ignore[call-overload]
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            params={"lock_key": _SETUP_ADVISORY_LOCK_KEY},
        )


def _unique_tenant_slug(session: Session, base_slug: str) -> str:
    candidate = base_slug
    existing = session.exec(
        select(Tenant.id).where(col(Tenant.deleted_at).is_(None), col(Tenant.slug) == candidate)
    ).first()
    if existing is None:
        return candidate
    suffix = uuid.uuid4().hex[:6]
    trimmed = base_slug[: max(1, 63 - len(suffix) - 1)].rstrip("-") or "org"
    return f"{trimmed}-{suffix}"


def bootstrap_initial_admin(
    session: Session,
    *,
    email: str,
    password: str,
    display_name: str,
    organization_name: str = DEFAULT_ORGANIZATION_NAME,
    project_name: str = DEFAULT_PROJECT_NAME,
) -> tuple[User, Tenant, Project]:
    """Atomically create the initial admin, organization, and starter project.

    Raises ``SetupAlreadyCompletedError`` if any user account already exists,
    ``PasswordPolicyError`` if the password fails policy, or
    ``SetupValidationError`` for invalid email/name fields.
    """
    clean_email = _normalize_email(email)
    clean_name = display_name.strip()
    if not clean_name:
        raise SetupValidationError("Enter your name.")
    if len(clean_name) > 256:
        raise SetupValidationError("Name must be 256 characters or fewer.")

    clean_org = organization_name.strip() or DEFAULT_ORGANIZATION_NAME
    if len(clean_org) > 128:
        raise SetupValidationError("Organization name must be 128 characters or fewer.")

    clean_project = project_name.strip() or DEFAULT_PROJECT_NAME
    if len(clean_project) > 256:
        raise SetupValidationError("Project name must be 256 characters or fewer.")

    validate_new_password(password)

    _acquire_setup_lock(session)
    if not instance_needs_setup(session):
        raise SetupAlreadyCompletedError("Instance setup has already been completed.")

    tenant = session.exec(
        select(Tenant).where(col(Tenant.deleted_at).is_(None), col(Tenant.name) == clean_org)
    ).first()
    if tenant is None:
        slug = _unique_tenant_slug(session, _slugify_organization_name(clean_org))
        tenant = Tenant(
            name=clean_org,
            slug=slug,
            display_name=clean_org,
            status="active",
            settings_json={},
        )
        session.add(tenant)
        session.flush()
    # A member's access is a grant of one of these roles, so an organization
    # without them can hold nobody.
    from backend.modules.permissions.role_definitions import seed_builtin_roles

    seed_builtin_roles(session, tenant_id=tenant.id)

    admin = User(
        email=clean_email,
        display_name=clean_name,
        hashed_password=hash_password(password),
        auth_provider="local",
        is_active=True,
        is_admin=True,
        force_password_change=False,
        tenant_id=None,
    )
    session.add(admin)
    session.flush()

    project = Project(
        name=clean_project,
        description="Initial workspace created during instance setup.",
        owner_id=admin.id,
        tenant_id=tenant.id,
    )
    session.add(project)
    session.flush()

    return admin, tenant, project


__all__ = [
    "DEFAULT_ORGANIZATION_NAME",
    "DEFAULT_PROJECT_NAME",
    "SetupAlreadyCompletedError",
    "SetupCodeError",
    "SetupError",
    "SetupValidationError",
    "bootstrap_initial_admin",
    "instance_needs_setup",
    "log_setup_link",
    "require_setup_code",
    "setup_code",
]
