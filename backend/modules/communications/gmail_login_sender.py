"""Personal email through the user's own Gmail connector login.

A Gmail connector login (``ConnectorAccount``) belongs to the user who signed
in, not to a project, so it can back the user's personal sending account the
same way it backs their project connections. Sending needs the login's
``gmail.send`` action, which its owner turns on from the connection's page
(Google is asked for the send scope then). Nothing else is stored: no App
Password, no copied token.

Every send rechecks the grant under the login's row lock: the login is the
user's own, still active, still allows sending, and the tenant's connector
policy still allows personal logins to write. Token refresh is persisted on
the login itself, the one place every other use of it reads from.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.connectors.oauth.account_tokens import account_credentials
from backend.core.connectors.oauth.flow import OAuthFlowError, OAuthReconnectRequired
from backend.core.connectors.oauth.google import GMAIL_SEND_ACTION
from backend.core.connectors.security.accounts import require_account_access
from backend.core.connectors.security.step_tokens import record_rejected_account_token
from backend.core.db.session import get_session
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.communications.gmail_sender import (
    build_gmail_raw_message,
    gmail_mailbox_address,
    gmail_send_result,
    post_gmail_message,
)


@dataclass(frozen=True)
class GmailLogin:
    """One of the user's Gmail connector logins, as the sending page lists it.

    ``project_id`` is a project the user can open the login's connection page
    in (to allow sending or reconnect), or ``None`` when no connection in a
    project they can reach uses it.
    """

    id: uuid.UUID
    display_name: str
    status: str
    can_send: bool
    project_id: Optional[uuid.UUID]
    created_at: datetime


def _login_problem(
    session: Session,
    account: ConnectorAccount | None,
    *,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> Optional[str]:
    """Why this login cannot send as ``user_id`` right now, or ``None``.

    The account grant check is the connector's own (``require_account_access``
    with no project: the owner using their login directly). The checks before
    it only turn its common refusals into messages that say what to fix.
    """
    if (
        account is None
        or account.connector_type != "gmail"
        or account.owner_user_id != user_id
        or account.tenant_id != tenant_id
    ):
        return "Choose one of your own Gmail connections to send from"
    if account.status != "active":
        return "Your Gmail connection needs to be reconnected before it can send"
    if GMAIL_SEND_ACTION not in account.allowed_actions:
        return "Allow sending on your Gmail connection first"
    try:
        # Sends run for a person: the test send, or an email they approved.
        require_account_access(
            session,
            account,
            tenant_id=tenant_id,
            project_id=None,
            actor_id=user_id,
            action=GMAIL_SEND_ACTION,
            background=False,
        )
    except HTTPException as exc:
        return str(exc.detail)
    return None


def gmail_login_can_send(
    session: Session,
    account_id: uuid.UUID | None,
    *,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> bool:
    """Whether a send through this login would pass its grant checks now."""
    if account_id is None:
        return False
    account = session.get(ConnectorAccount, account_id)
    return _login_problem(session, account, user_id=user_id, tenant_id=tenant_id) is None


def list_gmail_logins(
    session: Session, *, user_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> list[GmailLogin]:
    """The user's own Gmail logins in this tenant, newest first."""
    from backend.core.auth.project_access import stored_user_principal, verify_project_access

    accounts = session.exec(
        select(ConnectorAccount)
        .where(
            ConnectorAccount.owner_user_id == user_id,
            ConnectorAccount.connector_type == "gmail",
            col(ConnectorAccount.tenant_id).is_(None)
            if tenant_id is None
            else ConnectorAccount.tenant_id == tenant_id,
            col(ConnectorAccount.status).in_(("active", "expired", "revoked")),
        )
        .order_by(col(ConnectorAccount.created_at).desc())
    ).all()
    if not accounts:
        return []
    principal = stored_user_principal(session, user_id)
    used_in: dict[uuid.UUID, list[uuid.UUID]] = {account.id: [] for account in accounts}
    for account_id, project_id in session.exec(
        select(ConnectorConfig.account_id, ConnectorConfig.project_id)
        .where(col(ConnectorConfig.account_id).in_(list(used_in)))
        .order_by(col(ConnectorConfig.created_at).desc())
    ).all():
        if account_id is not None:
            used_in[account_id].append(project_id)
    reachable_cache: dict[uuid.UUID, bool] = {}

    def reachable(project_id: uuid.UUID) -> bool:
        if project_id not in reachable_cache:
            try:
                verify_project_access(session, project_id, principal, capability="connector.read")
                reachable_cache[project_id] = True
            except HTTPException:
                reachable_cache[project_id] = False
        return reachable_cache[project_id]

    logins: list[GmailLogin] = []
    for account in accounts:
        candidates = [*used_in[account.id], *(uuid.UUID(value) for value in account.project_ids)]
        logins.append(
            GmailLogin(
                id=account.id,
                display_name=account.display_name,
                status=account.status,
                can_send=_login_problem(session, account, user_id=user_id, tenant_id=tenant_id)
                is None,
                project_id=next((pid for pid in dict.fromkeys(candidates) if reachable(pid)), None),
                created_at=account.created_at,
            )
        )
    return logins


def _access_token(account_id: uuid.UUID, *, user_id: uuid.UUID, tenant_id: uuid.UUID | None) -> str:
    """A live access token for the login, refreshed and persisted under its lock.

    Runs in its own session so a refreshed token, or a login marked expired
    because Google refused the refresh, survives whatever the caller's
    transaction does next.
    """
    with get_session() as session:
        account = session.exec(
            select(ConnectorAccount).where(ConnectorAccount.id == account_id).with_for_update()
        ).one_or_none()
        problem = _login_problem(session, account, user_id=user_id, tenant_id=tenant_id)
        if problem is not None:
            raise EmailDeliveryError(problem)
        assert account is not None  # nosec B101 - _login_problem refuses a missing login
        try:
            credentials = account_credentials(session, account)
        except OAuthReconnectRequired as exc:
            account.status = "expired"
            session.add(account)
            session.commit()
            raise EmailDeliveryError(
                "Google refused your Gmail connection's sign-in - reconnect it"
            ) from exc
        except OAuthFlowError as exc:
            raise EmailDeliveryError(f"Gmail sign-in could not be refreshed ({exc})") from exc
        session.commit()
    token = credentials.get("access_token")
    if not isinstance(token, str) or not token:
        raise EmailDeliveryError("Your Gmail connection holds no usable sign-in - reconnect it")
    return token


def gmail_login_mailbox(
    account_id: uuid.UUID, *, user_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> str:
    """The mailbox address Google reports for the login (its From line)."""
    return gmail_mailbox_address(_access_token(account_id, user_id=user_id, tenant_id=tenant_id))


def send_as_gmail_login(
    *,
    account_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    to: Any,
    subject: str,
    text: str | None = None,
    html: str | None = None,
    reply_to: str | None = None,
) -> dict[str, Any]:
    """Send one email as the user's Gmail login; every failure raises
    :class:`EmailDeliveryError`."""
    raw = build_gmail_raw_message(to=to, subject=subject, text=text, html=html, reply_to=reply_to)
    access_token = _access_token(account_id, user_id=user_id, tenant_id=tenant_id)
    response = post_gmail_message(access_token, raw)
    if response.status_code == 401:
        record_rejected_account_token(account_id, access_token, session_factory=get_session)
    return gmail_send_result(response, "your Gmail connection")


__all__ = [
    "GmailLogin",
    "gmail_login_can_send",
    "gmail_login_mailbox",
    "list_gmail_logins",
    "send_as_gmail_login",
]
