"""Durable refresh-token rotation for account-backed OAuth providers."""

import logging
import math
import time
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.connectors.oauth.flow import (
    OAuthFlowError,
    OAuthReconnectRequired,
    refresh_access_token,
)
from backend.core.connectors.oauth.identity import (
    IDENTIFIABLE_PROVIDERS,
    IdentityUnavailable,
    identity_from_credentials,
)
from backend.core.connectors.oauth.providers import OAUTH_PROVIDERS
from backend.core.connectors.oauth.spec import OAuthProviderSpec
from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.models.connectors.accounts import ConnectorAccount

logger = logging.getLogger(__name__)

#: Logins this process already asked their provider about, so one that cannot
#: answer is not asked again before every request.
_IDENTITY_ASKED: set[uuid.UUID] = set()


def rotating_credentials(spec: OAuthProviderSpec, response: dict[str, Any]) -> dict[str, Any]:
    token = response.get("access_token")
    if not isinstance(token, str) or not token:
        raise OAuthFlowError("Provider returned no access token. Reconnect the account.")
    if spec.key == "airtable" and response.get("expires_in") is None:
        raise OAuthFlowError("Provider returned no token expiry. Reconnect the account.")
    result: dict[str, Any] = {spec.stored_credential_key: token}
    if response.get("expires_in") is not None:
        try:
            seconds = float(response["expires_in"])
        except (TypeError, ValueError) as exc:
            raise OAuthFlowError(
                "Provider returned invalid token expiry. Reconnect the account."
            ) from exc
        refresh_token = response.get("refresh_token")
        if (
            not math.isfinite(seconds)
            or seconds <= 0
            or not isinstance(refresh_token, str)
            or not refresh_token
        ):
            raise OAuthFlowError(
                "Provider returned incomplete expiring credentials. Reconnect the account."
            )
        result.update(expires_at=time.time() + seconds, refresh_token=refresh_token)
    return result


def account_credentials(session: Session, account: ConnectorAccount) -> dict[str, Any]:
    """Caller holds the account lock and has checked live access before refresh."""
    credentials = decrypt_credentials(account.credentials_encrypted)
    spec = OAUTH_PROVIDERS.get(account.connector_type)
    # The provider spec says how its grant renews: rotating specs store an
    # expiring access token beside its refresh token, refresh-token specs store
    # only the refresh token. Anything else (no spec, workspace bearer tokens)
    # never refreshes.
    if spec is None or not (
        spec.persist_rotating_tokens or spec.token_response_credential_key == "refresh_token"
    ):
        return credentials
    expiring_access_only = spec.persist_rotating_tokens
    if "expires_at" not in credentials and expiring_access_only:
        return credentials
    try:
        expires_at = float(credentials.get("expires_at", 0))
    except (TypeError, ValueError) as exc:
        raise OAuthFlowError("Invalid token expiry. Reconnect the account.") from exc
    if math.isfinite(expires_at) and expires_at > time.time() + 60:
        return credentials
    response = refresh_access_token(
        spec,
        credentials["refresh_token"],
        tenant_id=credentials.get("oauth_client_tenant_id"),
    )
    if expiring_access_only:
        credentials.update(rotating_credentials(spec, response))
    else:
        from dataclasses import replace

        # Google may omit the unchanged refresh token; Microsoft and DocuSign
        # may rotate it.
        response = {
            **response,
            "refresh_token": response.get("refresh_token") or credentials.get("refresh_token"),
        }
        credentials.update(
            rotating_credentials(replace(spec, stored_credential_key="access_token"), response)
        )
    account.credentials_encrypted = encrypt_credentials(credentials)
    session.add(account)
    session.flush()
    return credentials


def learn_login_identity(account: ConnectorAccount, credentials: dict[str, Any]) -> None:
    """Record which provider account a login connected before Lodge recorded it uses.

    Asked once per process, with the credentials the caller just loaded. A
    provider that will not say leaves the login unnamed, as it was.
    """
    spec = OAUTH_PROVIDERS.get(account.connector_type)
    if (
        account.provider_login
        or account.id in _IDENTITY_ASKED
        or spec is None
        or spec.key not in IDENTIFIABLE_PROVIDERS
    ):
        return
    _IDENTITY_ASKED.add(account.id)
    try:
        from backend.core.connectors.sources.registry import SourceRegistry

        source_spec = SourceRegistry.get(account.connector_type).spec()
        if not source_spec.signs_in_with_provider(credentials):
            from backend.core.connectors.login_identity import resolver_for

            resolver = resolver_for(account.connector_type)
            if resolver.resolve is None:
                return
            identity = resolver.resolve(credentials, account.resource_config or {})
        else:
            identity = identity_from_credentials(spec.key, spec.stored_credential_key, credentials)
    except IdentityUnavailable as exc:
        logger.warning(
            "Could not tell which %s account login %s uses: %s", spec.key, account.id, exc
        )
        return
    account.provider_subject = identity.subject
    account.provider_login = identity.login


def learn_account_identity(session_factory, account_id: uuid.UUID) -> None:
    """Before a sync, record which provider account an unnamed login uses.

    Runs in its own transaction under the account lock, like every refresh.
    A login whose sign-in no longer works is left for the sync to report.
    """
    if account_id in _IDENTITY_ASKED:
        return
    from sqlmodel import select

    with session_factory() as session:
        account = session.exec(
            select(ConnectorAccount).where(ConnectorAccount.id == account_id).with_for_update()
        ).one_or_none()
        if account is None or account.provider_login or account.status != "active":
            return
        try:
            credentials = account_credentials(session, account)
        except OAuthFlowError as exc:
            logger.warning("Could not renew login %s to name its account: %s", account_id, exc)
            _IDENTITY_ASKED.add(account_id)
            return
        learn_login_identity(account, credentials)
        session.add(account)
        session.commit()


def credential_reader(
    session_factory, connector, credentials: dict, config: dict, *, action="read"
):
    """Recheck grants and refresh under one lock before each provider request."""
    if connector.account_id is None:
        return lambda: credentials

    def read() -> dict:
        from sqlmodel import select

        from backend.core.connectors.security.accounts import denied, load_connector_credentials
        from backend.models.connectors.configs import ConnectorConfig

        with session_factory() as session:
            current = session.get(ConnectorConfig, connector.id)
            if (
                current is None
                or current.project_id != connector.project_id
                or current.tenant_id != connector.tenant_id
                or current.account_id != connector.account_id
            ):
                raise denied()
            account = session.exec(
                select(ConnectorAccount)
                .where(
                    ConnectorAccount.id == current.account_id,
                )
                .with_for_update()
            ).one()
            load_connector_credentials(
                session,
                current,
                actor_id=credentials.get("__lodge_actor_id"),
                action=action,
                background=bool(credentials.get("__lodge_background")),
                config=config,
            )
            try:
                result = account_credentials(session, account)
            except OAuthReconnectRequired:
                account.status = "expired"
                session.add(account)
                session.commit()
                raise
            learn_login_identity(account, result)
            session.add(account)
            session.commit()
            return result

    return read
