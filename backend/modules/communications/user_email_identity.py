"""Per-user email account persistence and delivery resolution."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Optional, cast

from cryptography.fernet import InvalidToken
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import (
    decrypt_credentials,
    encrypt_credentials,
)
from backend.models.access.user_email_identity import UserEmailIdentity
from backend.modules.communications.email_sender import (
    RESEND_FROM_ADDRESS_SECRET,
    RESEND_REPLY_TO_SECRET,
    EmailDeliveryError,
    is_email_shaped,
)
from backend.modules.communications.gmail_login_sender import (
    gmail_login_can_send,
    gmail_login_mailbox,
    send_as_gmail_login,
)
from backend.modules.tenants.secrets import get_secret

logger = logging.getLogger(__name__)

EmailProvider = Literal["resend", "gmail"]
RESEND_API_KEY = "resend.api_key"
_SECRET_KEYS = frozenset({RESEND_API_KEY})


class EmailIdentityError(ValueError):
    """A personal email account setting is invalid."""


@dataclass(frozen=True)
class UserSenderIdentity:
    from_address: Optional[str]
    reply_to: Optional[str]


@dataclass(frozen=True)
class EmailRoute:
    """The transport and sender identity a send resolves to, before any
    provider call. ``kind`` names the transport; ``provider`` is the personal
    provider when ``kind`` is ``"personal"`` and ``None`` otherwise."""

    kind: Literal["personal", "tenant_smtp", "tenant_resend"]
    provider: Optional[EmailProvider]
    from_address: Optional[str]
    reply_to: Optional[str]


@dataclass(frozen=True)
class UserEmailAccount:
    provider: Optional[EmailProvider]
    from_address: Optional[str]
    reply_to: Optional[str]
    gmail_address: Optional[str]
    gmail_account_id: Optional[uuid.UUID]
    resend_api_key_configured: bool
    #: The chosen Gmail login passes its send checks right now (owned, active,
    #: sending allowed, permitted by tenant policy).
    gmail_login_can_send: bool
    resend_api_key_updated_at: Optional[datetime]

    @property
    def gmail_ready(self) -> bool:
        return self.gmail_login_can_send and self.gmail_address is not None

    @property
    def ready(self) -> bool:
        if self.provider == "resend":
            return self.resend_api_key_configured and self.from_address is not None
        if self.provider == "gmail":
            return self.gmail_ready
        return False


def _row_for(
    session: Session,
    user_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID | None = None,
    enforce_tenant: bool = False,
) -> Optional[UserEmailIdentity]:
    statement = select(UserEmailIdentity).where(UserEmailIdentity.user_id == user_id)
    if enforce_tenant:
        statement = statement.where(UserEmailIdentity.tenant_id == tenant_id)
    return session.exec(statement).one_or_none()


def _validate_optional_address(value: Optional[str], *, field: str) -> Optional[str]:
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        return None
    if not is_email_shaped(trimmed):
        raise EmailIdentityError(f"{field} must be a valid email address")
    return trimmed


def _credentials(row: UserEmailIdentity | None) -> dict[str, str]:
    if row is None or not row.credentials_encrypted:
        return {}
    try:
        payload = decrypt_credentials(row.credentials_encrypted)
    except (InvalidToken, ValueError, TypeError):
        logger.exception("User %s email credential bundle could not be decrypted", row.user_id)
        return {}
    return {
        key: value
        for key, value in payload.items()
        if key in _SECRET_KEYS and isinstance(value, str) and value
    }


def _account(session: Session, row: UserEmailIdentity | None) -> UserEmailAccount:
    secrets = _credentials(row)
    gmail_account_id = row.gmail_account_id if row else None
    return UserEmailAccount(
        provider=(
            cast(EmailProvider, row.provider)
            if row and row.provider in {"resend", "gmail"}
            else None
        ),
        from_address=row.from_address if row else None,
        reply_to=row.reply_to if row else None,
        gmail_address=row.gmail_address if row else None,
        gmail_account_id=gmail_account_id,
        resend_api_key_configured=RESEND_API_KEY in secrets,
        gmail_login_can_send=row is not None
        and gmail_login_can_send(
            session, gmail_account_id, user_id=row.user_id, tenant_id=row.tenant_id
        ),
        resend_api_key_updated_at=row.resend_api_key_updated_at if row else None,
    )


def get_user_email_account(
    session: Session,
    user_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID | None = None,
    enforce_tenant: bool = False,
) -> UserEmailAccount:
    return _account(
        session,
        _row_for(
            session,
            user_id,
            tenant_id=tenant_id,
            enforce_tenant=enforce_tenant,
        ),
    )


def get_user_email_identity(session: Session, user_id: uuid.UUID) -> UserSenderIdentity:
    account = get_user_email_account(session, user_id)
    return UserSenderIdentity(
        from_address=account.from_address,
        reply_to=account.reply_to,
    )


def set_user_email_account(
    session: Session,
    *,
    user_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    provider: Optional[str],
    from_address: Optional[str],
    reply_to: Optional[str],
    gmail_account_id: Optional[uuid.UUID],
) -> UserEmailAccount:
    """Save the user's sending account.

    Choosing a Gmail login asks Google for its mailbox address, which is both
    the proof the login can be used and the From line every send will carry.
    Keeping the login already chosen skips that call; a different login, or
    one whose address was never recorded, makes it again.
    """
    normalized_provider = (provider or "").strip().lower() or None
    if normalized_provider not in {None, "resend", "gmail"}:
        raise EmailIdentityError("Provider must be Resend or Gmail")
    clean_from = _validate_optional_address(from_address, field="From address")
    clean_reply = _validate_optional_address(reply_to, field="Reply-to address")
    row = _row_for(session, user_id)
    if row is None:
        row = UserEmailIdentity(user_id=user_id, tenant_id=tenant_id)
    if normalized_provider == "gmail" and gmail_account_id is None:
        raise EmailIdentityError("Choose the Gmail connection to send from")
    if gmail_account_id is not None and (
        gmail_account_id != row.gmail_account_id
        or row.gmail_address is None
        or row.tenant_id != tenant_id
    ):
        try:
            row.gmail_address = gmail_login_mailbox(
                gmail_account_id, user_id=user_id, tenant_id=tenant_id
            )
        except EmailDeliveryError as exc:
            raise EmailIdentityError(str(exc)) from exc
    elif gmail_account_id is None:
        row.gmail_address = None
    row.gmail_account_id = gmail_account_id
    row.tenant_id = tenant_id
    row.provider = normalized_provider
    row.from_address = clean_from
    row.reply_to = clean_reply
    session.add(row)
    session.flush()
    return _account(session, row)


def set_user_email_identity(
    session: Session,
    *,
    user_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    from_address: Optional[str],
    reply_to: Optional[str],
) -> UserSenderIdentity:
    current = get_user_email_account(session, user_id)
    account = set_user_email_account(
        session,
        user_id=user_id,
        tenant_id=tenant_id,
        provider=current.provider,
        from_address=from_address,
        reply_to=reply_to,
        gmail_account_id=current.gmail_account_id,
    )
    return UserSenderIdentity(account.from_address, account.reply_to)


def set_user_email_secret(
    session: Session,
    *,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    key: str,
    value: str,
) -> UserEmailAccount:
    if key not in _SECRET_KEYS:
        raise EmailIdentityError(f"{key!r} is not a personal email credential")
    clean_value = value.strip()
    if not clean_value:
        raise EmailIdentityError("Credential value must be non-empty")
    if len(clean_value) > 4096:
        raise EmailIdentityError("Credential value is too long")
    row = _row_for(session, user_id)
    if row is None:
        row = UserEmailIdentity(user_id=user_id, tenant_id=tenant_id)
    row.tenant_id = tenant_id
    secrets = _credentials(row)
    secrets[key] = clean_value
    row.credentials_encrypted = encrypt_credentials(secrets)
    row.resend_api_key_updated_at = datetime.now(timezone.utc)
    session.add(row)
    session.flush()
    return _account(session, row)


def clear_user_email_secret(
    session: Session,
    *,
    user_id: uuid.UUID,
    key: str,
) -> UserEmailAccount:
    if key not in _SECRET_KEYS:
        raise EmailIdentityError(f"{key!r} is not a personal email credential")
    row = _row_for(session, user_id)
    if row is None:
        return _account(session, None)
    secrets = _credentials(row)
    secrets.pop(key, None)
    row.credentials_encrypted = encrypt_credentials(secrets) if secrets else None
    row.resend_api_key_updated_at = None
    session.add(row)
    session.flush()
    return _account(session, row)


def clear_user_email_identity(session: Session, user_id: uuid.UUID) -> bool:
    row = _row_for(session, user_id)
    if row is None or (row.from_address is None and row.reply_to is None):
        return False
    row.from_address = None
    row.reply_to = None
    session.add(row)
    return True


def clear_user_email_account(session: Session, user_id: uuid.UUID) -> bool:
    row = _row_for(session, user_id)
    if row is None:
        return False
    session.delete(row)
    return True


def send_personal_email(
    session: Session,
    *,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    provider: str | None = None,
    from_address: str | None = None,
    to: object,
    subject: str,
    text: str | None = None,
    html: str | None = None,
    reply_to: str | None = None,
) -> dict[str, object]:
    row = _row_for(session, user_id, tenant_id=tenant_id, enforce_tenant=True)
    account = _account(session, row)
    selected_provider = provider or account.provider
    if row is None or selected_provider is None:
        raise EmailDeliveryError("Choose and configure a personal email provider first")
    secrets = _credentials(row)
    effective_reply_to = reply_to or account.reply_to
    if selected_provider == "resend":
        from backend.modules.communications.email_sender import send_resend_email

        api_key = secrets.get(RESEND_API_KEY)
        effective_from = from_address or account.from_address
        if not api_key or not effective_from:
            raise EmailDeliveryError("Personal Resend requires an API key and from address")
        return send_resend_email(
            api_key=api_key,
            from_address=effective_from,
            to=to,
            subject=subject,
            text=text,
            html=html,
            reply_to=effective_reply_to,
        )
    if selected_provider != "gmail":
        raise EmailDeliveryError(f"Unsupported personal email provider {selected_provider!r}")
    if account.gmail_account_id is None:
        raise EmailDeliveryError("Choose the Gmail connection to send from first")
    return send_as_gmail_login(
        account_id=account.gmail_account_id,
        user_id=user_id,
        tenant_id=tenant_id,
        to=to,
        subject=subject,
        text=text,
        html=html,
        reply_to=effective_reply_to,
    )


def resolve_email_route(
    session: Session,
    *,
    user_id: uuid.UUID | None,
    tenant_id: uuid.UUID | None,
    requested_provider: str | None,
    from_address: str | None = None,
    reply_to: str | None = None,
) -> EmailRoute:
    """Which mailbox a send would leave from, resolved without transmitting.

    :func:`send_user_or_tenant_email` dispatches on this, and the approval
    preview reads its ``from_address`` -- so what an operator is shown before
    approving is the same decision the send itself makes, not a second guess
    that can drift away from it.
    """
    account = (
        get_user_email_account(
            session,
            user_id,
            tenant_id=tenant_id,
            enforce_tenant=True,
        )
        if user_id is not None
        else _account(session, None)
    )
    provider = requested_provider or "resend"
    personal: Optional[EmailProvider] = None
    if requested_provider is None and account.provider is not None and user_id is not None:
        personal = account.provider
    # An explicit "gmail" names a project's Gmail connector and stays on that
    # caller-owned path. A requested tenant SMTP send goes out through the
    # user's own Gmail login instead when they have one ready.
    elif user_id is not None and (
        (provider == "resend" and account.resend_api_key_configured)
        or (provider == "smtp" and account.gmail_ready)
    ):
        personal = cast(EmailProvider, "gmail" if provider == "smtp" else provider)
    if personal is not None:
        return EmailRoute(
            kind="personal",
            provider=personal,
            from_address=(
                account.gmail_address
                if personal == "gmail"
                else (from_address or account.from_address)
            ),
            reply_to=reply_to or account.reply_to,
        )
    if provider == "smtp":
        # The mailbox itself lives in the tenant secret store and is read only
        # by whoever needs the string -- the send resolves it as it connects,
        # the preview through ``resolve_tenant_smtp_sender``. What the route
        # settles here is the part that drifted: personal account or tenant.
        return EmailRoute(
            kind="tenant_smtp",
            provider=None,
            from_address=None,
            reply_to=reply_to,
        )
    tenant_from = from_address or account.from_address
    if not tenant_from and tenant_id is not None:
        tenant_from = get_secret(session, tenant_id=tenant_id, key=RESEND_FROM_ADDRESS_SECRET)
    tenant_reply = reply_to or account.reply_to
    if not tenant_reply and tenant_id is not None:
        tenant_reply = get_secret(session, tenant_id=tenant_id, key=RESEND_REPLY_TO_SECRET)
    return EmailRoute(
        kind="tenant_resend",
        provider=None,
        from_address=tenant_from or None,
        reply_to=tenant_reply,
    )


def send_user_or_tenant_email(
    session: Session,
    *,
    user_id: uuid.UUID | None,
    tenant_id: uuid.UUID | None,
    requested_provider: str | None,
    from_address: str | None,
    reply_to: str | None,
    to: object,
    subject: str,
    text: str | None = None,
    html: str | None = None,
) -> dict[str, object]:
    route = resolve_email_route(
        session,
        user_id=user_id,
        tenant_id=tenant_id,
        requested_provider=requested_provider,
        from_address=from_address,
        reply_to=reply_to,
    )
    if route.kind == "personal":
        assert user_id is not None  # nosec B101 - a personal route requires one
        return send_personal_email(
            session,
            user_id=user_id,
            tenant_id=tenant_id,
            provider=route.provider,
            from_address=route.from_address,
            to=to,
            subject=subject,
            text=text,
            html=html,
            reply_to=route.reply_to,
        )
    if route.kind == "tenant_smtp":
        from backend.modules.communications.smtp_sender import send_tenant_smtp_email

        return send_tenant_smtp_email(
            session,
            tenant_id=tenant_id,
            to=to,
            subject=subject,
            text=text,
            html=html,
            reply_to=route.reply_to,
        )
    from backend.modules.communications.email_sender import send_tenant_email

    return send_tenant_email(
        session,
        tenant_id=tenant_id,
        from_address=route.from_address or "",
        to=to,
        subject=subject,
        text=text,
        html=html,
        reply_to=route.reply_to,
    )


__all__ = [
    "RESEND_API_KEY",
    "EmailIdentityError",
    "EmailRoute",
    "UserEmailAccount",
    "UserSenderIdentity",
    "clear_user_email_identity",
    "clear_user_email_account",
    "clear_user_email_secret",
    "get_user_email_account",
    "get_user_email_identity",
    "resolve_email_route",
    "send_personal_email",
    "send_user_or_tenant_email",
    "set_user_email_account",
    "set_user_email_identity",
    "set_user_email_secret",
]
