"""Refresh expiring OAuth grants before creating an action proposal."""

import time

from fastapi import HTTPException

from backend.core.connectors.oauth.account_tokens import credential_reader
from backend.core.connectors.oauth.flow import OAuthFlowError, OAuthReconnectRequired


def check_step_tokens(connector, credentials, requirement) -> None:
    if not connector.account_id or "expires_at" not in credentials:
        return
    try:
        expires_at = float(credentials["expires_at"])
    except (TypeError, ValueError):
        raise requirement.needed() from None
    if expires_at > time.time() + 60:
        return
    if not credentials.get("refresh_token"):
        raise requirement.needed()
    from backend.core.db.session import get_session

    try:
        credential_reader(
            get_session,
            connector,
            credentials,
            connector.config_json or {},
            action=requirement.actions[0],
        )()
    except OAuthReconnectRequired as exc:
        raise requirement.needed() from exc
    except OAuthFlowError as exc:
        raise HTTPException(
            503, "The service could not refresh sign-in. Try again shortly."
        ) from exc


def _retire_if_current(session, target, access_token: str, status: str) -> None:
    """Mark ``target`` (already locked) retired unless a concurrent refresh
    replaced the rejected token."""
    from backend.core.connectors.security.crypto import decrypt_credentials

    if decrypt_credentials(target.credentials_encrypted).get("access_token") != access_token:
        return
    target.status = status
    session.add(target)
    session.commit()


def _session_factory_or_default(session_factory):
    if session_factory is not None:
        return session_factory
    from backend.core.db.session import get_session

    return get_session


def record_rejected_token(connector, access_token: str, *, session_factory=None) -> None:
    """Retire a rejected grant only if a concurrent refresh has not replaced it."""
    from sqlmodel import select

    from backend.models.connectors.accounts import ConnectorAccount
    from backend.models.connectors.configs import ConnectorConfig

    with _session_factory_or_default(session_factory)() as session:
        current = session.exec(
            select(ConnectorConfig).where(ConnectorConfig.id == connector.id).with_for_update()
        ).first()
        if (
            current is None
            or current.project_id != connector.project_id
            or current.tenant_id != connector.tenant_id
        ):
            return
        if not current.account_id:
            _retire_if_current(session, current, access_token, "error")
            return
        account = session.exec(
            select(ConnectorAccount)
            .where(ConnectorAccount.id == current.account_id)
            .with_for_update()
        ).one()
        _retire_if_current(session, account, access_token, "expired")


def record_rejected_account_token(account_id, access_token: str, *, session_factory=None) -> None:
    """The same, for a login used directly rather than through a connection
    (a personal email account sending as the user's Gmail login)."""
    from sqlmodel import select

    from backend.models.connectors.accounts import ConnectorAccount

    with _session_factory_or_default(session_factory)() as session:
        account = session.exec(
            select(ConnectorAccount).where(ConnectorAccount.id == account_id).with_for_update()
        ).one_or_none()
        if account is not None:
            _retire_if_current(session, account, access_token, "expired")
