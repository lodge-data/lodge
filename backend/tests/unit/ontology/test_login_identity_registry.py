"""Every connector type names the account its saved sign-in belongs to.

The registry walk fails for a connector type added without an identity
resolver, so a new connector cannot reintroduce silent account swaps. The
family tests check that each way of naming an account catches a replaced
credential that belongs to someone else, and asks nothing when it cannot.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import HTTPException

from backend.core.connectors.login_identity import judge_credential_change, resolver_for
from backend.core.connectors.login_identity_resolvers import RESOLVERS
from backend.core.connectors.oauth.identity import IDENTIFIABLE_PROVIDERS
from backend.core.connectors.oauth.providers import (
    OAUTH_PROVIDERS,
    PROVIDER_SIGN_IN_CREDENTIAL_KEY,
)
from backend.core.connectors.sources import SourceRegistry


def _registered_types() -> list[str]:
    return sorted(SourceRegistry.list_types())


@pytest.mark.parametrize("connector_type", _registered_types())
def test_every_registered_connector_declares_how_it_names_its_account(connector_type):
    resolver = resolver_for(connector_type)

    assert resolver.how.strip()
    spec = SourceRegistry.get(connector_type).spec()
    if spec.supports_oauth:
        assert resolver.provider_sign_in
        assert resolver.resolve is not None
    if resolver.resolve is None:
        # Only a connector with no outside account may skip naming one.
        assert not spec.supports_oauth


def test_no_resolver_names_a_connector_that_does_not_exist():
    assert set(RESOLVERS) == set(_registered_types())


def test_every_oauth_provider_can_name_its_account():
    assert set(OAUTH_PROVIDERS) <= IDENTIFIABLE_PROVIDERS


# --- Families ---------------------------------------------------------------


def _judge(kind, old, new, config=None):
    return judge_credential_change(kind, old, new, config or {})


def test_database_password_change_on_the_same_user_asks_nothing():
    config = {"endpoint": "db.example.com", "catalog": "sales", "username": "analyst", "port": 5432}

    identity, change = _judge("managed_postgres", {"password": "a"}, {"password": "b"}, config)

    assert (identity, change) == (None, None)
    login = resolver_for("managed_postgres").resolve({}, config)
    assert login.login == "analyst on db.example.com:5432/sales"


def test_account_named_by_a_saved_value_catches_another_account():
    identity, change = _judge(
        "twilio",
        {"account_sid": "AC111", "auth_token": "x"},
        {"account_sid": "AC222", "auth_token": "y"},
    )

    assert change is not None
    assert (change.old.login, change.new.login) == ("Twilio account AC111", "Twilio account AC222")
    assert identity == change.new


def test_new_secret_for_the_same_account_asks_nothing():
    judged = _judge(
        "twilio",
        {"account_sid": "AC111", "auth_token": "x"},
        {"account_sid": "AC111", "auth_token": "y"},
    )

    assert judged == (None, None)


def test_pasted_token_is_asked_who_it_belongs_to(mock_httpx):
    def whoami(request: httpx.Request) -> httpx.Response:
        token = request.headers["Authorization"].removeprefix("Bearer ")
        person = {"old": ("1", "info@example.com"), "new": ("2", "sgrove@example.com")}[token]
        return httpx.Response(200, json={"data": {"gid": person[0], "email": person[1]}})

    mock_httpx.get("https://app.asana.com/api/1.0/users/me").mock(side_effect=whoami)

    _, change = _judge("asana", {"access_token": "old"}, {"access_token": "new"})

    assert change is not None
    assert (change.old.login, change.new.login) == ("info@example.com", "sgrove@example.com")


def test_unnameable_new_key_for_a_known_account_is_refused(mock_httpx):
    mock_httpx.get("https://api.github.com/user").mock(
        side_effect=lambda request: (
            httpx.Response(200, json={"id": 7, "login": "octo"})
            if request.headers["Authorization"] == "Bearer old"
            else httpx.Response(401)
        )
    )

    with pytest.raises(HTTPException) as refused:
        _judge("github", {"personal_access_token": "old"}, {"personal_access_token": "new"})

    assert refused.value.status_code == 422


def test_provider_sign_in_tokens_renew_without_asking(mock_httpx):
    old = {"access_token": "a", PROVIDER_SIGN_IN_CREDENTIAL_KEY: True}
    new = {"access_token": "b", PROVIDER_SIGN_IN_CREDENTIAL_KEY: True}

    assert _judge("asana", old, new) == (None, None)
    assert _judge("hubspot", old, new) == (None, None)
    assert _judge("google_drive", {"refresh_token": "a"}, {"refresh_token": "b"}) == (None, None)
    assert not mock_httpx.calls


def test_hubspot_service_key_identifies_portal_via_bearer_header(mock_httpx):
    def details(request: httpx.Request) -> httpx.Response:
        token = request.headers["Authorization"].removeprefix("Bearer ")
        portal = {"pat-na2-old": 111, "pat-na2-new": 222}[token]
        return httpx.Response(200, json={"portalId": portal})

    mock_httpx.get("https://api.hubapi.com/account-info/v3/details").mock(side_effect=details)

    _, change = _judge(
        "hubspot",
        {"access_token": "pat-na2-old"},
        {"access_token": "pat-na2-new"},
    )

    assert change is not None
    assert (change.old.subject, change.new.subject) == ("111", "222")
    assert (change.old.login, change.new.login) == ("HubSpot account 111", "HubSpot account 222")


def test_cloud_keys_are_named_by_the_identity_aws_reports(monkeypatch):
    class Sts:
        def __init__(self, key):
            self.key = key

        def get_caller_identity(self):
            return {"Arn": f"arn:aws:iam::{self.key}:user/reader"}

    monkeypatch.setattr("boto3.client", lambda _name, **kwargs: Sts(kwargs["aws_access_key_id"]))

    _, change = _judge(
        "s3",
        {"access_key_id": "111", "secret_access_key": "s"},
        {"access_key_id": "222", "secret_access_key": "t"},
        {"region": "us-east-1"},
    )

    assert change is not None
    assert change.new.login == "arn:aws:iam::222:user/reader"


def test_azure_storage_is_named_by_its_connection_string():
    _, change = _judge(
        "azure_blob",
        {"connection_string": "DefaultEndpointsProtocol=https;AccountName=finance;AccountKey=a"},
        {"connection_string": "DefaultEndpointsProtocol=https;AccountName=marketing;AccountKey=b"},
    )

    assert change is not None
    assert change.new.login == "Azure storage account marketing"


def test_jira_key_for_another_person_on_the_site_is_a_change():
    config = {"site_url": "https://acme.atlassian.net"}

    _, change = _judge(
        "jira",
        {"email": "info@acme.com", "api_token": "a"},
        {"email": "sgrove@acme.com", "api_token": "b"},
        config,
    )

    assert change is not None
    assert change.new.login == "sgrove@acme.com on acme.atlassian.net"


@pytest.mark.parametrize("connector_type", ["fred", "paperless_parts", "machine_telemetry", "nws"])
def test_connectors_without_an_account_never_refuse(connector_type):
    assert _judge(connector_type, {"api_key": "a"}, {"api_key": "b"}) == (None, None)
