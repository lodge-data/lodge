"""A provider reconnect cannot overwrite a revoked or changed account."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api.connectors.oauth_account_state import begin_account_signin, check_account_signin
from backend.models.connectors.accounts import ConnectorAccount


def test_reconnect_preserves_account_until_callback_and_rejects_intervening_changes():
    account = ConnectorAccount(
        connector_type="gmail", display_name="Mail", credentials_encrypted="encrypted-example"
    )
    request = SimpleNamespace(session={})
    begin_account_signin(request, account)
    assert account.status == "active"
    assert check_account_signin(request, account) is True
    account.status = "revoked"
    with pytest.raises(HTTPException) as exc:
        check_account_signin(request, account)
    assert exc.value.status_code == 409


def test_pending_setup_is_distinct_from_reconnect():
    account = ConnectorAccount(
        connector_type="gmail", display_name="Mail", credentials_encrypted="", status="pending"
    )
    request = SimpleNamespace(session={})
    begin_account_signin(request, account)
    assert check_account_signin(request, account) is False
