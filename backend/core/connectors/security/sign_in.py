"""Whether a connection signs in through its provider or with a pasted key.

Most OAuth connectors only sign in through the provider. A few (Slack, Asana,
Jira, Dropbox Sign) also take a key, so each connection is judged by where its
own credentials came from.
"""

from __future__ import annotations

from sqlmodel import Session

from backend.core.connectors.security.crypto import decrypt_credentials
from backend.core.connectors.sources.spec import ConfigSpec
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig


def account_signs_in_with_provider(spec: ConfigSpec, account: ConnectorAccount) -> bool:
    if not spec.supports_oauth or not spec.api_key_alternative:
        return spec.supports_oauth
    return spec.signs_in_with_provider(decrypt_credentials(account.credentials_encrypted))


def connection_signs_in_with_provider(
    session: Session, spec: ConfigSpec, connector: ConnectorConfig
) -> bool:
    if not spec.supports_oauth or not spec.api_key_alternative:
        return spec.supports_oauth
    if connector.account_id is None:
        return spec.signs_in_with_provider(decrypt_credentials(connector.credentials_encrypted))
    account = session.get(ConnectorAccount, connector.account_id)
    return account is not None and account_signs_in_with_provider(spec, account)
