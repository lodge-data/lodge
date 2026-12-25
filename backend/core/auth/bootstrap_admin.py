"""Env-driven first-admin bootstrap for fresh deployments.

Provisioning sets ``LODGE_BOOTSTRAP_ADMIN_EMAIL``; on the first boot of
a deployment with no admin, startup creates that user as a system admin
(no tenant scope, no password) and logs a one-time password-setup URL
for the operator to hand over. The log pipeline holds a live credential
until that first password is set; treat logs as secret-bearing during
provisioning. A PROVISIONED admin (any active admin with a password or
from SSO) makes this a permanent no-op, so it never touches an
already-provisioned deployment and stays idempotent across restarts.
While the bootstrap admin is still passwordless, each restart reissues
the URL (lost-log recovery); the previous token is expired by the
reissue. Dev seed scripts are unaffected and remain the local-dev path.
"""

from __future__ import annotations

import logging

from sqlalchemy import func, text
from sqlmodel import Session, select

from backend.config import settings
from backend.core.auth.password_setup import (
    PASSWORD_SETUP_TOKEN_TTL,
    absolute_password_setup_url,
    build_password_setup_path,
    issue_password_setup_token,
)
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User

logger = logging.getLogger("lodge")

# Serializes concurrent startups (uvicorn --workers N all run the
# lifespan): exactly one worker bootstraps; the rest see its commit.
_BOOTSTRAP_LOCK_KEY = 0x1_B007_AD31


def ensure_bootstrap_admin(session: Session) -> User | None:
    """Create the bootstrap admin when configured and none exists.

    Returns the created user, or None when bootstrap did not run.
    """
    email = (settings.bootstrap_admin_email or "").strip().lower()
    if not email:
        return None
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _BOOTSTRAP_LOCK_KEY})
    provisioned_admin = session.exec(
        select(User)
        .where(
            User.is_admin == True,  # noqa: E712
            User.is_active == True,  # noqa: E712
            (User.hashed_password.is_not(None)) | (User.auth_provider != "local"),  # type: ignore[union-attr]
        )
        .limit(1)
    ).first()
    if provisioned_admin is not None:
        # A real admin exists (password set, or SSO-managed): the
        # bootstrap channel is closed for good, even if a stale
        # passwordless bootstrap account is still around.
        return None
    bootstrap_user = session.exec(select(User).where(func.lower(User.email) == email)).first()
    if bootstrap_user is not None:
        # Lost-log recovery: our own passwordless admin gets a fresh
        # setup link on restart. Anything else with this address is a
        # privilege change nobody reviewed; refuse loudly.
        if (
            bootstrap_user.is_admin
            and bootstrap_user.is_active
            and bootstrap_user.auth_provider == "local"
            and bootstrap_user.hashed_password is None
        ):
            plaintext, _token = issue_password_setup_token(
                session, user=bootstrap_user, created_by_user_id=None
            )
            record_event(
                session=session,
                event_type="bootstrap.admin.setup_link_reissued",
                actor_email=email,
                target_type="user",
                target_id=str(bootstrap_user.id),
                details={"email": email},
            )
            session.commit()
            _log_setup_url(email, plaintext)
        else:
            logger.error(
                "bootstrap admin %s already exists as a non-admin user; "
                "not promoting it automatically. Grant admin via the DB or "
                "choose a different LODGE_BOOTSTRAP_ADMIN_EMAIL.",
                email,
            )
        return None
    user = User(
        email=email,
        display_name=email.split("@", 1)[0],
        is_admin=True,
        tenant_id=None,
        auth_provider="local",
        hashed_password=None,
        force_password_change=True,
    )
    session.add(user)
    session.flush()
    plaintext, _token = issue_password_setup_token(session, user=user, created_by_user_id=None)
    record_event(
        session=session,
        event_type="bootstrap.admin.created",
        actor_email=email,
        target_type="user",
        target_id=str(user.id),
        details={"email": email},
    )
    session.commit()
    _log_setup_url(email, plaintext)
    return user


def _log_setup_url(email: str, plaintext_token: str) -> None:
    setup_path = build_password_setup_path(plaintext_token)
    # Unlike email, the operator log can fall back to a bare path when
    # no public origin is configured.
    setup_url = absolute_password_setup_url(setup_path, tenant_id=None) or setup_path
    ttl_hours = int(PASSWORD_SETUP_TOKEN_TTL.total_seconds() // 3600)
    logger.info(
        "Bootstrap admin %s: one-time password setup URL (valid %dh; a "
        "restart reissues it until the password is set): %s",
        email,
        ttl_hours,
        setup_url,
    )


__all__ = ["ensure_bootstrap_admin"]
