from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, col, select

from backend.core.auth.local import hash_password
from backend.models.access.password_tokens import PasswordSetupToken
from backend.models.access.users import User

PASSWORD_SETUP_TOKEN_TTL = timedelta(hours=24)
MIN_PASSWORD_LENGTH = 12
PASSPHRASE_LENGTH = 16
MAX_PASSWORD_LENGTH = 256


class PasswordSetupError(ValueError):
    pass


class InvalidPasswordSetupToken(PasswordSetupError):
    pass


class PasswordPolicyError(PasswordSetupError):
    pass


def hash_setup_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def build_password_setup_path(token: str) -> str:
    return f"/set-password?token={token}"


def absolute_password_setup_url(setup_path: str, *, tenant_id: uuid.UUID | None) -> str | None:
    """Absolute setup URL from the tenant's email-link domain or the
    deployment's public origin, or None when neither exists (emails and
    operator logs cannot use window.location)."""
    from backend.core.enterprise_hooks import link_origin

    origin = link_origin(tenant_id)
    if not origin:
        return None
    return f"{origin}{setup_path}"


def validate_new_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"Password must be at most {MAX_PASSWORD_LENGTH} characters.")
    if len(set(password)) < 4:
        raise PasswordPolicyError("Password must use at least 4 distinct characters.")
    classes = sum(
        (
            any(ch.isupper() for ch in password),
            any(ch.islower() for ch in password),
            any(ch.isdigit() for ch in password),
            any(not ch.isalnum() for ch in password),
        )
    )
    required_classes = 2 if len(password) >= PASSPHRASE_LENGTH else 3
    if classes < required_classes:
        raise PasswordPolicyError(
            "Password must include at least three of: uppercase letter, lowercase letter, "
            "number, and symbol (or be a 16+ character passphrase with at least two)."
        )


def invalidate_password_links(session: Session, user_id: uuid.UUID, now: datetime) -> None:
    for existing in session.exec(
        select(PasswordSetupToken).where(
            PasswordSetupToken.user_id == user_id, col(PasswordSetupToken.used_at).is_(None)
        )
    ).all():
        existing.used_at = now
        session.add(existing)


def _reset_binding(user: User, secret: str) -> str:
    return hash_setup_token(f"{secret}:{user.tenant_id}:{user.email}:{user.hashed_password}")


def issue_password_setup_token(
    session: Session,
    *,
    user: User,
    created_by_user_id: uuid.UUID | None,
    reset: bool = False,
) -> tuple[str, PasswordSetupToken]:
    """A public reset request must never invalidate an existing invite."""
    now = datetime.now(timezone.utc)
    plaintext = secrets.token_urlsafe(32)
    if reset:
        plaintext = f"reset.{plaintext}.{_reset_binding(user, plaintext)}"
    else:
        invalidate_password_links(session, user.id, now)
    row = PasswordSetupToken(
        user_id=user.id,
        token_hash=hash_setup_token(plaintext),
        expires_at=now + (timedelta(hours=1) if reset else PASSWORD_SETUP_TOKEN_TTL),
        delivered_via_email=reset,
        created_by_user_id=created_by_user_id,
    )
    session.add(row)
    return plaintext, row


def consume_password_setup_token(
    session: Session,
    *,
    token: str,
    password: str,
) -> User:
    validate_new_password(password)
    # Serialize consumption of sibling links on the user before checking use.
    user = session.exec(
        select(User)
        .join(PasswordSetupToken, PasswordSetupToken.user_id == User.id)
        .where(PasswordSetupToken.token_hash == hash_setup_token(token))
        .with_for_update(of=User)
        .execution_options(populate_existing=True)
    ).first()
    row = session.exec(
        select(PasswordSetupToken).where(
            PasswordSetupToken.token_hash == hash_setup_token(token),
            PasswordSetupToken.used_at.is_(None),  # type: ignore[union-attr]
        )
    ).first()
    if row is None:
        raise InvalidPasswordSetupToken("Password setup link is invalid or has already been used.")

    expires_at = row.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    if expires_at < now:
        raise InvalidPasswordSetupToken("Password setup link has expired.")

    if user is None or not user.is_active or user.auth_provider != "local":
        raise InvalidPasswordSetupToken("Password setup link is no longer valid.")

    if token.startswith("reset."):
        from backend.core.enterprise_hooks import oidc_available
        from backend.models.tenants.tenants import Tenant

        tenant = session.get(Tenant, user.tenant_id) if user.tenant_id else None
        if oidc_available() or not tenant or tenant.status != "active" or tenant.deleted_at:
            raise InvalidPasswordSetupToken("Password reset link is no longer valid.")
        _, secret, binding = token.split(".")
        if not secrets.compare_digest(binding, _reset_binding(user, secret)):
            raise InvalidPasswordSetupToken("Password reset link is no longer valid.")
    invalidate_password_links(session, user.id, now)
    user.hashed_password = hash_password(password)
    user.force_password_change = False
    user.updated_at = now
    # An email-delivered link proves mailbox ownership; a link the admin
    # copied to a clipboard proves nothing about the inbox.
    if row.delivered_via_email and user.email_verified_at is None:
        user.email_verified_at = now
    session.add(user)
    return user
