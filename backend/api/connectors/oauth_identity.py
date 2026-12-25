"""Keep a reconnect on the provider account its login already uses.

A login's credentials belong to one provider account. Reconnecting it (to
renew the sign-in or grant a new permission) sends the owner through the
provider's account chooser, where picking a different account would replace
the credentials and leave every source chosen through the old account
unreadable. So a reconnect that returns a different account changes nothing
unless its owner asked to switch to exactly that account.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urlencode

from fastapi import HTTPException, Request
from sqlmodel import Session

from backend.api.connectors.oauth_account_state import (
    DIRECTORY_UPDATE,
    SHEETS_UPDATE,
    STATE_KEY,
)
from backend.core.connectors.oauth.google import GMAIL_SEND_ACTION
from backend.core.connectors.oauth.identity import (
    IdentityUnavailable,
    ProviderIdentity,
    identity_from_credentials,
    identity_from_sign_in,
)
from backend.core.connectors.oauth.spec import OAuthProviderSpec
from backend.models.connectors.accounts import ConnectorAccount

logger = logging.getLogger(__name__)

#: The provider account the owner confirmed switching a login to.
SWITCH_TO_KEY = "oauth_switch_to"
#: Upgrade action -> the authorize flag that asks for it again.
UPGRADE_FLAGS = {
    SHEETS_UPDATE: "enable_sheets_update",
    DIRECTORY_UPDATE: "enable_directory_update",
    GMAIL_SEND_ACTION: "enable_gmail_send",
}

_LOGIN_RE = re.compile(r"[^\x00-\x1f\x7f]{1,320}")


def checked_login(value: str | None) -> str | None:
    """A provider login named in a request: at most 320 printable characters."""
    if value is None:
        return None
    value = value.strip()
    if not _LOGIN_RE.fullmatch(value):
        raise ValueError("Enter the account as it appears at the provider.")
    return value


def stored_identity(account: ConnectorAccount) -> ProviderIdentity | None:
    if not account.provider_login:
        return None
    return ProviderIdentity(subject=account.provider_subject, login=account.provider_login)


def remember_identity(account: ConnectorAccount, identity: ProviderIdentity) -> None:
    account.provider_subject = identity.subject
    account.provider_login = identity.login


def current_identity(
    session: Session, account: ConnectorAccount, spec: OAuthProviderSpec
) -> ProviderIdentity | None:
    """The account a login's current credentials belong to, recorded on first ask.

    Logins connected before Lodge recorded the account are asked once, with
    their own credentials. A login whose credentials no longer work has no
    account to keep, so it answers None.
    """
    known = stored_identity(account)
    if known is not None or account.status == "pending":
        return known
    from backend.core.connectors.oauth.account_tokens import account_credentials
    from backend.core.connectors.oauth.flow import OAuthFlowError
    from backend.core.connectors.oauth.providers import OAuthConfigError

    try:
        credentials = account_credentials(session, account)
        identity = identity_from_credentials(spec.key, spec.stored_credential_key, credentials)
    except (IdentityUnavailable, OAuthFlowError, OAuthConfigError, KeyError) as exc:
        logger.warning(
            "Could not tell which %s account login %s used before reconnecting: %s",
            spec.key,
            account.id,
            exc,
        )
        return None
    remember_identity(account, identity)
    session.add(account)
    return identity


@dataclass(frozen=True)
class SignInIdentity:
    """What a sign-in returned, judged against the login it reconnects."""

    signed_in_as: ProviderIdentity | None
    expected: ProviderIdentity | None
    confirmed_switch: bool

    @property
    def mismatch(self) -> bool:
        return (
            self.expected is not None
            and self.signed_in_as is not None
            and not self.signed_in_as.same_account(self.expected)
        )


def judge_sign_in(
    request: Request,
    session: Session,
    account: ConnectorAccount,
    spec: OAuthProviderSpec,
    *,
    reconnect: bool,
    token_response: dict,
    credentials: dict,
) -> SignInIdentity:
    """Name the account a sign-in returned and the one its login expects.

    Raises when a reconnect of a known account cannot say which account it
    returned: replacing the credentials blind is how a login changes hands.
    """
    expected = current_identity(session, account, spec) if reconnect else None
    try:
        signed_in_as: ProviderIdentity | None = identity_from_sign_in(
            spec.key, token_response, credentials
        )
    except IdentityUnavailable as exc:
        if expected is not None:
            raise HTTPException(
                502,
                f"Lodge couldn't confirm which {spec.display_name} account you signed in "
                "as, so it kept the current sign-in. Try again.",
            ) from exc
        logger.warning("Could not tell which %s account signed in: %s", spec.key, exc)
        signed_in_as = None
    switch_to = request.session.get(SWITCH_TO_KEY)
    confirmed = (
        isinstance(switch_to, str)
        and signed_in_as is not None
        and signed_in_as.login.casefold() == switch_to.casefold()
    )
    return SignInIdentity(signed_in_as=signed_in_as, expected=expected, confirmed_switch=confirmed)


def apply_sign_in_identity(account: ConnectorAccount, judged: SignInIdentity) -> bool:
    """Record the account the new credentials belong to. True when the login switched accounts."""
    if judged.signed_in_as is None:
        return False
    switched = judged.mismatch
    if switched and judged.expected is not None:
        account.previous_provider_login = judged.expected.login
    remember_identity(account, judged.signed_in_as)
    return switched


def mismatch_path(
    request: Request, project_id: str, account: ConnectorAccount, judged: SignInIdentity
) -> str:
    """Where Connections shows the owner what happened and lets them choose."""
    assert judged.signed_in_as is not None and judged.expected is not None
    query = {
        "connection_account": str(account.id),
        "login_type": account.connector_type,
        "login_mismatch": judged.signed_in_as.login,
        "expected_login": judged.expected.login,
    }
    upgrade = request.session.get(STATE_KEY, {}).get("upgrade")
    if upgrade in UPGRADE_FLAGS:
        query["retry_flag"] = UPGRADE_FLAGS[upgrade]
    return f"/projects/{project_id}/connections?{urlencode(query)}"


__all__ = [
    "SWITCH_TO_KEY",
    "SignInIdentity",
    "apply_sign_in_identity",
    "checked_login",
    "current_identity",
    "judge_sign_in",
    "mismatch_path",
    "remember_identity",
    "stored_identity",
]
