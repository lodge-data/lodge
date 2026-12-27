"""Which provider account a set of connector credentials belongs to.

A connected login is one account at the provider: a Google email, a Microsoft
user, a Slack workspace. Lodge compares that account across sign-ins so a
reconnect that comes back as someone else never silently replaces the
credentials, and names it wherever the login is shown.

Each provider answers from its sign-in response where it can (Google's
``id_token``), otherwise from one "who am I" request made with the token.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_TIMEOUT = 15.0


class IdentityUnavailable(RuntimeError):
    """The provider did not say which account a token belongs to."""


@dataclass(frozen=True)
class ProviderIdentity:
    """One account at a provider.

    ``subject`` is the provider's stable id when it gives one; ``login`` is how
    people know the account (an email, or a workspace or company name).
    """

    subject: str | None
    login: str

    def same_account(self, other: ProviderIdentity) -> bool:
        """Whether both name one account: by stable id when both have it, else by login."""
        if self.subject and other.subject:
            return self.subject == other.subject
        return self.login.casefold() == other.login.casefold()


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _identity(subject: object, login: object, *, fallback_login: object = None) -> ProviderIdentity:
    shown = _text(login) or _text(fallback_login)
    if shown is None:
        raise IdentityUnavailable("The provider did not name the signed-in account.")
    return ProviderIdentity(subject=_text(subject), login=shown)


def _get_json(url: str, token: str, *, headers: Mapping[str, str] | None = None) -> Any:
    """GET ``url`` as the token's account. Raises ``IdentityUnavailable`` on any failure."""
    try:
        with httpx.Client(timeout=_TIMEOUT, follow_redirects=False) as client:
            response = client.get(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                    **(headers or {}),
                },
            )
    except httpx.RequestError as exc:
        raise IdentityUnavailable(f"Could not reach {url}") from exc
    if response.status_code != 200:
        raise IdentityUnavailable(f"{url} answered {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise IdentityUnavailable(f"{url} returned an unreadable answer") from exc


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def id_token_claims(id_token: str) -> dict[str, Any]:
    """The claims of an OpenID ``id_token``.

    The token came straight from the provider's token endpoint over TLS in
    exchange for Lodge's own code and client secret, so OpenID Connect Core
    3.1.3.7 lets the client trust it without checking its signature.
    """
    parts = id_token.split(".")
    if len(parts) != 3:
        raise IdentityUnavailable("The sign-in returned a malformed id_token.")
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except (binascii.Error, ValueError) as exc:
        raise IdentityUnavailable("The sign-in returned an unreadable id_token.") from exc
    if not isinstance(claims, dict):
        raise IdentityUnavailable("The sign-in returned an unreadable id_token.")
    return claims


# --- Google ---------------------------------------------------------------

_GOOGLE_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
#: Asked of tokens granted before Lodge requested ``openid email``: each
#: product's own "who am I", answered with the scopes that login already has.
_GOOGLE_PRODUCT_WHOAMI: dict[str, tuple[str, Callable[[Any], object]]] = {
    "google_drive": (
        "https://www.googleapis.com/drive/v3/about?fields=user(emailAddress)",
        lambda body: _dict(_dict(body).get("user")).get("emailAddress"),
    ),
    "gmail": (
        "https://gmail.googleapis.com/gmail/v1/users/me/profile",
        lambda body: _dict(body).get("emailAddress"),
    ),
    "google_calendar": (
        "https://www.googleapis.com/calendar/v3/users/me/calendarList/primary",
        lambda body: _dict(body).get("id"),
    ),
}


def _google_from_response(key: str, response: Mapping[str, Any]) -> ProviderIdentity | None:
    id_token = response.get("id_token")
    if not isinstance(id_token, str) or not id_token:
        return None
    claims = id_token_claims(id_token)
    return _identity(claims.get("sub"), claims.get("email"))


def _google_whoami(key: str, token: str) -> ProviderIdentity:
    try:
        body = _dict(_get_json(_GOOGLE_USERINFO, token))
        return _identity(body.get("sub"), body.get("email"))
    except IdentityUnavailable:
        product = _GOOGLE_PRODUCT_WHOAMI.get(key)
        if product is None:
            raise
        url, read = product
        return _identity(None, read(_get_json(url, token)))


# --- Other providers ------------------------------------------------------


def _microsoft(token: str) -> ProviderIdentity:
    body = _dict(
        _get_json("https://graph.microsoft.com/v1.0/me?$select=id,userPrincipalName,mail", token)
    )
    return _identity(body.get("id"), body.get("mail"), fallback_login=body.get("userPrincipalName"))


def _notion_user(owner: object) -> ProviderIdentity:
    user = _dict(_dict(owner).get("user"))
    return _identity(
        user.get("id"), _dict(user.get("person")).get("email"), fallback_login=user.get("name")
    )


def _notion(token: str) -> ProviderIdentity:
    body = _dict(
        _get_json(
            "https://api.notion.com/v1/users/me",
            token,
            headers={"Notion-Version": "2022-06-28"},
        )
    )
    return _notion_user(_dict(body.get("bot")).get("owner"))


def _slack(token: str) -> ProviderIdentity:
    try:
        with httpx.Client(timeout=_TIMEOUT, follow_redirects=False) as client:
            response = client.post(
                "https://slack.com/api/auth.test", headers={"Authorization": f"Bearer {token}"}
            )
        body = _dict(response.json())
    except (httpx.RequestError, ValueError) as exc:
        raise IdentityUnavailable("Could not ask Slack which workspace this is") from exc
    if body.get("ok") is not True:
        raise IdentityUnavailable("Slack did not say which workspace this is")
    # A bot login is the workspace it was installed into.
    return _identity(body.get("team_id"), body.get("team"), fallback_login=body.get("team_id"))


def _github(token: str) -> ProviderIdentity:
    body = _dict(_get_json("https://api.github.com/user", token))
    return _identity(body.get("id") and str(body["id"]), body.get("login"))


def _hubspot(token: str) -> ProviderIdentity:
    if token.startswith("pat-"):
        body = _dict(_get_json("https://api.hubapi.com/account-info/v3/details", token))
        portal = body.get("portalId")
        return _identity(
            str(portal) if portal is not None else None,
            f"HubSpot account {portal}" if portal is not None else None,
        )
    body = _dict(_get_json(f"https://api.hubapi.com/oauth/v1/access-tokens/{token}", token))
    hub, user = body.get("hub_id"), body.get("user_id")
    subject = f"{hub}:{user}" if hub is not None and user is not None else None
    return _identity(subject, body.get("user"))


def _salesloft(token: str) -> ProviderIdentity:
    data = _dict(_dict(_get_json("https://api.salesloft.com/v2/me", token)).get("data"))
    return _identity(data.get("id") and str(data["id"]), data.get("email"))


def _asana_user(data: object) -> ProviderIdentity:
    user = _dict(data)
    return _identity(
        user.get("gid") or user.get("id") and str(user["id"]),
        user.get("email"),
        fallback_login=user.get("name"),
    )


def _asana(token: str) -> ProviderIdentity:
    return _asana_user(
        _dict(_get_json("https://app.asana.com/api/1.0/users/me", token)).get("data")
    )


def _jira(token: str) -> ProviderIdentity:
    body = _dict(_get_json("https://api.atlassian.com/me", token))
    return _identity(body.get("account_id"), body.get("email"), fallback_login=body.get("name"))


def _airtable(token: str) -> ProviderIdentity:
    body = _dict(_get_json("https://api.airtable.com/v0/meta/whoami", token))
    return _identity(body.get("id"), body.get("email"), fallback_login=body.get("id"))


def _docusign(token: str) -> ProviderIdentity:
    from backend.core.connectors.oauth.docusign_callback import userinfo_url

    body = _dict(_get_json(userinfo_url(), token))
    return _identity(body.get("sub"), body.get("email"), fallback_login=body.get("name"))


def _dropbox_sign(token: str) -> ProviderIdentity:
    account = _dict(_dict(_get_json("https://api.hellosign.com/v3/account", token)).get("account"))
    return _identity(account.get("account_id"), account.get("email_address"))


def _quickbooks(credentials: Mapping[str, Any]) -> ProviderIdentity:
    # A QuickBooks login is the company it was bound to at sign-in.
    realm = _text(credentials.get("realm_id"))
    if realm is None:
        raise IdentityUnavailable("This QuickBooks login has no company.")
    return ProviderIdentity(subject=realm, login=f"QuickBooks company {realm}")


#: Provider key -> "who am I" with an access token.
_WHOAMI: dict[str, Callable[[str], ProviderIdentity]] = {
    "onedrive": _microsoft,
    "notion": _notion,
    "slack": _slack,
    "github": _github,
    "hubspot": _hubspot,
    "salesloft": _salesloft,
    "asana": _asana,
    "jira": _jira,
    "airtable": _airtable,
    "docusign": _docusign,
    "dropbox_sign": _dropbox_sign,
}
GOOGLE_PROVIDER_KEYS = frozenset({"google_drive", "gmail", "google_calendar", "google_directory"})
#: Every provider key Lodge can name the signed-in account for.
IDENTIFIABLE_PROVIDERS = frozenset({*_WHOAMI, *GOOGLE_PROVIDER_KEYS, "quickbooks"})


def _access_token(credentials: Mapping[str, Any], stored_key: str) -> str:
    for key in ("access_token", stored_key):
        token = credentials.get(key)
        if isinstance(token, str) and token:
            return token
    raise IdentityUnavailable("No access token to ask the provider with.")


def _from_token(key: str, token: str) -> ProviderIdentity:
    if key in GOOGLE_PROVIDER_KEYS:
        return _google_whoami(key, token)
    whoami = _WHOAMI.get(key)
    if whoami is None:
        raise IdentityUnavailable(f"Lodge cannot name {key} accounts.")
    return whoami(token)


def identity_from_sign_in(
    provider_key: str,
    token_response: Mapping[str, Any],
    credentials: Mapping[str, Any],
) -> ProviderIdentity:
    """The account a fresh sign-in returned, from its response or one request."""
    if provider_key == "quickbooks":
        return _quickbooks(credentials)
    if provider_key in GOOGLE_PROVIDER_KEYS:
        found = _google_from_response(provider_key, token_response)
        if found is not None:
            return found
    if provider_key == "notion" and token_response.get("owner"):
        return _notion_user(token_response.get("owner"))
    if provider_key == "slack" and isinstance(token_response.get("team"), dict):
        team = _dict(token_response.get("team"))
        return _identity(team.get("id"), team.get("name"), fallback_login=team.get("id"))
    if provider_key == "asana" and isinstance(token_response.get("data"), dict):
        return _asana_user(token_response.get("data"))
    token = token_response.get("access_token")
    if not isinstance(token, str) or not token:
        raise IdentityUnavailable("The sign-in returned no access token.")
    return _from_token(provider_key, token)


def identity_from_credentials(
    provider_key: str, stored_key: str, credentials: Mapping[str, Any]
) -> ProviderIdentity:
    """The account stored, already refreshed credentials belong to."""
    if provider_key == "quickbooks":
        return _quickbooks(credentials)
    return _from_token(provider_key, _access_token(credentials, stored_key))


__all__ = [
    "GOOGLE_PROVIDER_KEYS",
    "IDENTIFIABLE_PROVIDERS",
    "IdentityUnavailable",
    "ProviderIdentity",
    "id_token_claims",
    "identity_from_credentials",
    "identity_from_sign_in",
]
