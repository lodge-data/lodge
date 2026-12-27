"""How each connector type names the account its saved sign-in belongs to.

Every registered connector type declares one entry. Most name an account: a
provider login (an email, a workspace, a company), or what a key or password
is bound to (a database user on a host, a cloud account, an instance). A few
declare that no account exists to name (public data, a key that only lifts a
rate limit, a password Lodge issues), and say why. The registry contract test
fails for any connector type without an entry.

``inputs`` are the saved values that decide the account. Replacing a key
re-checks the account only when one of them changed, so a password change on
the same database user, or an OAuth token renewal, asks nothing.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.core.connectors.login_identity_instances import INSTANCE_IDENTITY_SPECS
from backend.core.connectors.oauth.identity import (
    IDENTIFIABLE_PROVIDERS,
    IdentityUnavailable,
    ProviderIdentity,
    identity_from_credentials,
)
from backend.core.connectors.oauth.providers import OAUTH_PROVIDERS, is_provider_sign_in_credentials

Values = Mapping[str, Any]
Resolve = Callable[[Values, Values], ProviderIdentity]


@dataclass(frozen=True)
class IdentityResolver:
    """How one connector type names its account.

    ``resolve`` is None only for a connector with no account to name;
    ``how`` then says why. ``provider_sign_in`` marks types whose sign-in goes
    through the provider's OAuth screen, which the sign-in callback guards.
    """

    how: str
    resolve: Resolve | None
    inputs: tuple[str, ...] = ()
    provider_sign_in: bool = False


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _required(values: Values, key: str) -> str:
    value = _text(values.get(key))
    if value is None:
        raise IdentityUnavailable(f"No {key} is saved.")
    return value


def _host(value: object) -> str:
    text = _text(value)
    if text is None:
        raise IdentityUnavailable("No address is saved.")
    parsed = urlsplit(text if "://" in text else f"https://{text}")
    if not parsed.hostname:
        raise IdentityUnavailable("The saved address has no host.")
    return parsed.hostname.lower()


def _who(
    url: str, headers: Mapping[str, str], read: Callable[[Any], tuple[object, object]]
) -> ProviderIdentity:
    try:
        with httpx.Client(timeout=15.0, follow_redirects=False) as client:
            response = client.get(url, headers={"Accept": "application/json", **headers})
        body = response.json() if response.status_code == 200 else None
    except (httpx.RequestError, ValueError) as exc:
        raise IdentityUnavailable(f"Could not ask {urlsplit(url).hostname} who this is") from exc
    if not isinstance(body, dict):
        raise IdentityUnavailable(f"{urlsplit(url).hostname} did not say who this is")
    subject, login = read(body)
    shown = _text(login) or _text(subject)
    if shown is None:
        raise IdentityUnavailable(f"{urlsplit(url).hostname} did not name the account")
    return ProviderIdentity(subject=_text(str(subject)) if subject else None, login=shown)


def _bearer(credentials: Values, key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {_required(credentials, key)}"}


def _dig(body: Any, *path: str) -> Any:
    for part in path:
        body = body.get(part) if isinstance(body, dict) else None
    return body


# --- Families -------------------------------------------------------------


def _database(host_key: str, database_key: str) -> Resolve:
    """A database login is a user on one database of one server."""

    def resolve(_credentials: Values, config: Values) -> ProviderIdentity:
        host = _host(config.get(host_key))
        database = _required(config, database_key)
        user = _required(config, "username")
        port = _text(str(config.get("port") or ""))
        place = f"{host}:{port}" if port else host
        return ProviderIdentity(
            subject=f"{user.lower()}@{place}/{database}", login=f"{user} on {place}/{database}"
        )

    return resolve


#: Settings that hold an address; the instance is named by its host.
_ADDRESS_SETTINGS = frozenset({"hostname", "endpoint", "base_url", "dataset_url"})


def _instance(*keys: str, label: str) -> Resolve:
    """A token that only works against the one instance its settings name."""

    def resolve(_credentials: Values, config: Values) -> ProviderIdentity:
        parts = [
            _host(config.get(key)) if key in _ADDRESS_SETTINGS else _required(config, key)
            for key in keys
        ]
        place = "/".join(parts)
        return ProviderIdentity(subject=place.lower(), login=f"{label} {place}")

    return resolve


def _credential(key: str, label: str) -> Resolve:
    """An account named by a saved value: an account SID, an Apple ID, a username."""

    def resolve(credentials: Values, _config: Values) -> ProviderIdentity:
        value = _required(credentials, key)
        return ProviderIdentity(subject=value.lower(), login=f"{label}{value}")

    return resolve


def _aws(credentials: Values, config: Values) -> ProviderIdentity:
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        caller = boto3.client(
            "sts",
            region_name=_text(config.get("region")) or "us-east-1",
            aws_access_key_id=_required(credentials, "access_key_id"),
            aws_secret_access_key=_required(credentials, "secret_access_key"),
            aws_session_token=_text(credentials.get("session_token")),
        ).get_caller_identity()
    except (BotoCoreError, ClientError) as exc:
        raise IdentityUnavailable("AWS did not say which account these keys belong to") from exc
    arn = _text(caller.get("Arn"))
    if arn is None:
        raise IdentityUnavailable("AWS did not say which account these keys belong to")
    return ProviderIdentity(subject=arn, login=arn)


_AZURE_ACCOUNT = re.compile(r"(?:^|;)\s*AccountName=([^;]+)", re.IGNORECASE)


def _azure_blob(credentials: Values, config: Values) -> ProviderIdentity:
    found = _AZURE_ACCOUNT.search(_text(credentials.get("connection_string")) or "")
    account = (
        found.group(1).strip().lower() if found else _host(config.get("account_url")).split(".")[0]
    )
    return ProviderIdentity(subject=account, login=f"Azure storage account {account}")


def _jira(credentials: Values, config: Values) -> ProviderIdentity:
    email = _required(credentials, "email")
    site = _host(config.get("site_url"))
    return ProviderIdentity(subject=f"{email.lower()}@{site}", login=f"{email} on {site}")


def _epicor(credentials: Values, config: Values) -> ProviderIdentity:
    host = _host(config.get("baq_url"))
    user = _text(credentials.get("username"))
    if user is None:
        return ProviderIdentity(subject=host, login=f"Epicor at {host}")
    return ProviderIdentity(subject=f"{user.lower()}@{host}", login=f"{user} on {host}")


def _zoominfo(credentials: Values, _config: Values) -> ProviderIdentity:
    user = _required(credentials, "username")
    return ProviderIdentity(subject=user.lower(), login=user)


# --- Keys that belong to one account at the provider ----------------------


def _asana(credentials: Values, _config: Values) -> ProviderIdentity:
    return _who(
        "https://app.asana.com/api/1.0/users/me",
        _bearer(credentials, "access_token"),
        lambda body: (
            _dig(body, "data", "gid"),
            _dig(body, "data", "email") or _dig(body, "data", "name"),
        ),
    )


def _slack(credentials: Values, _config: Values) -> ProviderIdentity:
    try:
        with httpx.Client(timeout=15.0, follow_redirects=False) as client:
            body = client.post(
                "https://slack.com/api/auth.test", headers=_bearer(credentials, "access_token")
            ).json()
    except (httpx.RequestError, ValueError) as exc:
        raise IdentityUnavailable("Could not ask Slack which workspace this is") from exc
    if not isinstance(body, dict) or body.get("ok") is not True or not body.get("team_id"):
        raise IdentityUnavailable("Slack did not say which workspace this is")
    return ProviderIdentity(
        subject=str(body["team_id"]), login=str(body.get("team") or body["team_id"])
    )


def _notion(credentials: Values, _config: Values) -> ProviderIdentity:
    return _who(
        "https://api.notion.com/v1/users/me",
        {**_bearer(credentials, "access_token"), "Notion-Version": "2022-06-28"},
        lambda body: (
            _dig(body, "bot", "workspace_id") or body.get("id"),
            _dig(body, "bot", "workspace_name") or body.get("name"),
        ),
    )


def _github(credentials: Values, _config: Values) -> ProviderIdentity:
    return _who(
        "https://api.github.com/user",
        _bearer(credentials, "personal_access_token"),
        lambda body: (body.get("id"), body.get("login")),
    )


def _airtable(credentials: Values, _config: Values) -> ProviderIdentity:
    return _who(
        "https://api.airtable.com/v0/meta/whoami",
        _bearer(credentials, "api_key"),
        lambda body: (body.get("id"), body.get("email") or body.get("id")),
    )


def _dropbox_sign(credentials: Values, _config: Values) -> ProviderIdentity:
    key = base64.b64encode(f"{_required(credentials, 'api_key')}:".encode()).decode()
    return _who(
        "https://api.hellosign.com/v3/account",
        {"Authorization": f"Basic {key}"},
        lambda body: (_dig(body, "account", "account_id"), _dig(body, "account", "email_address")),
    )


def _salesforce(credentials: Values, config: Values) -> ProviderIdentity:
    host = _host(config.get("hostname"))
    return _who(
        f"https://{host}/services/oauth2/userinfo",
        _bearer(credentials, "access_token"),
        lambda body: (body.get("user_id"), body.get("preferred_username") or body.get("email")),
    )


def _databricks(credentials: Values, config: Values) -> ProviderIdentity:
    host = _host(config.get("endpoint"))
    found = _who(
        f"https://{host}/api/2.0/preview/scim/v2/Me",
        _bearer(credentials, "access_token"),
        lambda body: (body.get("id"), body.get("userName")),
    )
    return ProviderIdentity(subject=f"{host}/{found.subject}", login=f"{found.login} on {host}")


def _bluesky(credentials: Values, _config: Values) -> ProviderIdentity:
    return _who(
        "https://bsky.social/xrpc/com.atproto.server.getSession",
        _bearer(credentials, "publishing_token"),
        lambda body: (body.get("did"), body.get("handle")),
    )


def _reddit(credentials: Values, _config: Values) -> ProviderIdentity:
    return _who(
        "https://oauth.reddit.com/api/v1/me",
        {**_bearer(credentials, "publishing_token"), "User-Agent": "LodgeConnectorBot/1.0"},
        lambda body: (body.get("id"), body.get("name")),
    )


def _wikidata(credentials: Values, _config: Values) -> ProviderIdentity:
    return _who(
        "https://meta.wikimedia.org/w/rest.php/oauth2/resource/profile",
        _bearer(credentials, "publishing_token"),
        lambda body: (body.get("sub"), body.get("username")),
    )


# --- Provider sign-in, with or without a pasted key -----------------------


def _hubspot(credentials: Values, _config: Values) -> ProviderIdentity:
    return _who(
        "https://api.hubapi.com/account-info/v3/details",
        _bearer(credentials, "access_token"),
        lambda b: (
            (b["portalId"], f"HubSpot account {b['portalId']}")
            if b.get("portalId") is not None
            else (None, None)
        ),
    )


def _signed_in(provider: str, pasted: Resolve | None = None) -> Resolve:
    """A login made through the provider's sign-in, or a key pasted in its place."""
    spec = OAUTH_PROVIDERS[provider]

    def resolve(credentials: Values, config: Values) -> ProviderIdentity:
        if pasted is not None and not is_provider_sign_in_credentials(credentials):
            return pasted(credentials, config)
        return identity_from_credentials(provider, spec.stored_credential_key, credentials)

    return resolve


def _oauth(
    provider: str, how: str, pasted: Resolve | None = None, inputs: tuple[str, ...] = ()
) -> IdentityResolver:
    assert provider in IDENTIFIABLE_PROVIDERS, provider
    return IdentityResolver(
        how=how, resolve=_signed_in(provider, pasted), inputs=inputs, provider_sign_in=True
    )


def _none(why: str) -> IdentityResolver:
    return IdentityResolver(how=why, resolve=None)


_PUBLIC = "Public data: no sign-in, so there is no account to name."
_INSIDE = "Reads this Lodge project itself: no outside account."
_RATE_KEY = (
    "The key only identifies the caller to a public data service; every key reads the same data."
)

_AWS_RESOLVER = IdentityResolver(
    "The AWS identity the keys belong to, from STS.",
    _aws,
    ("access_key_id", "secret_access_key", "session_token"),
)
_DATABASES = {
    kind: IdentityResolver(
        how="The database user on the server and database the settings name.",
        resolve=_database("endpoint", "catalog"),
    )
    for kind in ("azure_sql", "managed_mysql", "managed_postgres", "redshift")
}
_INSTANCES = INSTANCE_IDENTITY_SPECS

RESOLVERS: dict[str, IdentityResolver] = {
    # Provider sign-in (OAuth).
    "google_drive": _oauth(
        "google_drive", "The Google account, from Google's id_token or its own APIs."
    ),
    "gmail": _oauth("gmail", "The Google account, from Google's id_token or Gmail's profile."),
    "google_calendar": _oauth(
        "google_calendar", "The Google account, from Google's id_token or the primary calendar."
    ),
    "google_directory": _oauth("google_directory", "The Google account, from Google's id_token."),
    "onedrive": _oauth("onedrive", "The Microsoft account, from Microsoft Graph /me."),
    "notion": _oauth(
        "notion", "The Notion user, from the sign-in or /v1/users/me.", _notion, ("access_token",)
    ),
    "hubspot": _oauth(
        "hubspot",
        "The HubSpot user and portal, from HubSpot's token information or account details.",
        _hubspot,
        ("access_token",),
    ),
    "salesloft": _oauth("salesloft", "The Salesloft user, from /v2/me."),
    "docusign": _oauth("docusign", "The DocuSign user, from DocuSign's userinfo."),
    "quickbooks": _oauth("quickbooks", "The QuickBooks company the sign-in chose."),
    "github": _oauth("github", "The GitHub user, from /user.", _github, ("personal_access_token",)),
    "airtable": _oauth(
        "airtable", "The Airtable user, from /v0/meta/whoami.", _airtable, ("api_key",)
    ),
    "asana": _oauth(
        "asana", "The Asana user, from the sign-in or /users/me.", _asana, ("access_token",)
    ),
    "slack": _oauth(
        "slack", "The Slack workspace, from the sign-in or auth.test.", _slack, ("access_token",)
    ),
    "jira": _oauth(
        "jira",
        "The Atlassian user, from /me, or the saved email on the saved site.",
        _jira,
        ("email",),
    ),
    "dropbox_sign": _oauth(
        "dropbox_sign", "The Dropbox Sign account, from /v3/account.", _dropbox_sign, ("api_key",)
    ),
    # Databases: a user on one server.
    **_DATABASES,
    "postgres_readonly": IdentityResolver(
        how="The database user on the server and database the settings name.",
        resolve=_database("host", "database"),
    ),
    # Cloud accounts.
    "s3": _AWS_RESOLVER,
    "dynamodb": _AWS_RESOLVER,
    "azure_blob": IdentityResolver(
        "The Azure storage account the connection string or address names.",
        _azure_blob,
        ("connection_string",),
    ),
    # Tokens and settings bound to one instance.
    **{
        k: IdentityResolver(how, _instance(*keys, label=label))
        for k, (how, keys, label) in _INSTANCES.items()
    },
    "salesforce": IdentityResolver(
        "The Salesforce user, from the org's userinfo.", _salesforce, ("access_token",)
    ),
    "databricks": IdentityResolver(
        "The Databricks user, from the workspace's SCIM /Me.", _databricks, ("access_token",)
    ),
    "epicor": IdentityResolver(
        "The Epicor user on the server the BAQ address names.", _epicor, ("username",)
    ),
    # Accounts named by a saved value.
    "twilio": IdentityResolver(
        "The Twilio account SID.", _credential("account_sid", "Twilio account "), ("account_sid",)
    ),
    "icloud_contacts": IdentityResolver(
        "The Apple ID.", _credential("apple_id", ""), ("apple_id",)
    ),
    "zoominfo": IdentityResolver("The ZoomInfo username.", _zoominfo, ("username",)),
    # Publishing accounts.
    "bluesky": IdentityResolver(
        "The Bluesky handle, from the session the token opens.", _bluesky, ("publishing_token",)
    ),
    "reddit": IdentityResolver("The Reddit user, from /api/v1/me.", _reddit, ("publishing_token",)),
    "wikidata": IdentityResolver(
        "The Wikimedia user, from the OAuth profile.", _wikidata, ("publishing_token",)
    ),
    # No account to name.
    "paperless_parts": _none(
        "Paperless Parts has no API that names the account an API token belongs to."
    ),
    "quo": _none("Quo has no API that names the workspace an API key belongs to."),
    "machine_telemetry": _none(
        "Lodge issues this password to devices; there is no outside account."
    ),
    **{
        k: _none(_RATE_KEY)
        for k in (
            "college_basketball_data",
            "college_football_data",
            "fred",
            "openfda",
            "courtlistener_recap",
        )
    },
    "firecrawl": _none("The key pays for a crawling service that reads public web pages."),
    "web_pages": _none("The key pays for a crawling service that reads public web pages."),
    **{
        k: _none(_PUBLIC)
        for k in (
            "arxiv",
            "clinicaltrials_gov",
            "coinbase_market_data",
            "coingecko",
            "espn",
            "gdelt",
            "hackernews",
            "hyperliquid_market_data",
            "nws",
            "openalex",
            "rss_atom",
            "sec_edgar",
            "usgs_earthquakes",
            "yahoo_finance",
            "yahoo_finance_live_market_data",
        )
    },
    **{
        k: _none(_INSIDE) for k in ("lodge_project_assets", "lodge_project_operations", "lodge_sms")
    },
}


__all__ = ["RESOLVERS", "IdentityResolver"]
