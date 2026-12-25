"""Provider-side setup a first-time user finishes from Lodge, and checks that name the fix."""

import json
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
import respx

from backend.api.connectors.setup import ConnectionSetup
from backend.core.connectors.providers.connection_access import ConnectionGrant
from backend.core.connectors.sources.docusign import CONNECT_KEY, LISTENER, DocuSignSource
from backend.core.connectors.sources.dropbox_sign import CALLBACK, DropboxSignSource
from backend.core.connectors.sources.google_calendar import GoogleCalendarSource
from backend.tests.support.wire_shape import assert_wire_unchanged

pytestmark = pytest.mark.unit

DS_BASE = "https://demo.docusign.net/restapi/v2.1/accounts/11111111-2222-3333-4444-555555555555"
DS_CREDENTIALS = {
    "access_token": "t",
    "base_uri": "https://demo.docusign.net",
    "account_id": "11111111-2222-3333-4444-555555555555",
}
SIGN_API = "https://api.hellosign.com/v3"
KEY = "A" * 43 + "="


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setattr(
        "backend.core.connectors.webhooks.verifiers.public_webhook_url",
        lambda connector_id: f"https://lodge.example.com/api/connectors/{connector_id}/webhook",
    )
    for module in ("docusign", "dropbox_sign"):
        monkeypatch.setattr(
            f"backend.core.connectors.sources.{module}.public_webhook_url",
            lambda connector_id: f"https://lodge.example.com/api/connectors/{connector_id}/webhook",
        )


def connector():
    return SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), tenant_id=uuid.uuid4())


def bound(monkeypatch, cls, module, provider_credentials, source_credentials=None):
    monkeypatch.setattr(
        f"backend.core.connectors.providers.{module}.client.open_connection",
        lambda *_a, **_k: ConnectionGrant(credentials=provider_credentials, config={}),
    )
    source = cls(source_credentials or {"__lodge_actor_id": "owner-1"}, {})
    target = connector()
    source.bind_runtime(session_factory=Mock(), connector=target)
    return source, target


@respx.mock
def test_docusign_setup_reports_listener_and_missing_key(monkeypatch, public):
    source, target = bound(monkeypatch, DocuSignSource, "docusign", DS_CREDENTIALS)
    respx.get(f"{DS_BASE}/connect").mock(
        return_value=httpx.Response(200, json={"configurations": [{"urlToPublishTo": "x"}]})
    )
    listener, key = source.connection_setup(target)
    assert listener["key"] == LISTENER and listener["status"] == "todo" and listener["can_apply"]
    assert listener["value"].endswith(f"/api/connectors/{target.id}/webhook")
    assert "Connect" in listener["instructions"]
    assert key["key"] == CONNECT_KEY and key["status"] == "todo" and key["input"]["secret"]
    # The key's paste box and a problem are sent only on the items that have them.
    assert_wire_unchanged(ConnectionSetup, {"items": [listener, key]})
    assert_wire_unchanged(ConnectionSetup, {"items": [{**listener, "problem": "Refused"}]})


@respx.mock
def test_docusign_set_it_up_creates_one_listener(monkeypatch, public):
    source, target = bound(monkeypatch, DocuSignSource, "docusign", DS_CREDENTIALS)
    respx.get(f"{DS_BASE}/connect").mock(
        return_value=httpx.Response(200, json={"configurations": []})
    )
    created = respx.post(f"{DS_BASE}/connect").mock(return_value=httpx.Response(201, json={}))
    source.apply_connection_setup(target, LISTENER)
    body = json.loads(created.calls.last.request.content)
    assert body["urlToPublishTo"].endswith(f"/api/connectors/{target.id}/webhook")
    assert body["includeHMAC"] == "true" and body["deliveryMode"] == "SIM"
    assert body["allowEnvelopePublish"] == "true"
    assert "envelope-completed" in body["events"]


@respx.mock
def test_docusign_non_admin_gets_plain_instructions(monkeypatch, public):
    source, target = bound(monkeypatch, DocuSignSource, "docusign", DS_CREDENTIALS)
    respx.get(f"{DS_BASE}/connect").mock(
        return_value=httpx.Response(403, json={"errorCode": "USER_LACKS_PERMISSIONS"})
    )
    with pytest.raises(ValueError, match="DocuSign administrator"):
        source.apply_connection_setup(target, LISTENER)


def test_docusign_pasted_key_is_checked_then_stored(monkeypatch, public):
    source, target = bound(
        monkeypatch,
        DocuSignSource,
        "docusign",
        DS_CREDENTIALS,
        {"__lodge_actor_id": "owner-1", "connect_hmac_keys": "B" * 43 + "="},
    )
    stored = Mock()
    monkeypatch.setattr("backend.core.connectors.sources.docusign.store_credential", stored)
    with pytest.raises(ValueError, match="44 characters"):
        source.apply_connection_setup(target, CONNECT_KEY, "copied the wrong thing")
    stored.assert_not_called()
    source.apply_connection_setup(target, CONNECT_KEY, f"  {KEY}\n")
    assert stored.call_args.kwargs["value"] == f"{'B' * 43}= {KEY}"
    assert stored.call_args.kwargs["actor_id"] == "owner-1"


@respx.mock
def test_docusign_setup_is_unavailable_off_public_https(monkeypatch):
    monkeypatch.setattr(
        "backend.core.connectors.sources.docusign.public_webhook_url", lambda _id: None
    )
    source, target = bound(monkeypatch, DocuSignSource, "docusign", DS_CREDENTIALS)
    listener, _ = source.connection_setup(target)
    assert listener["status"] == "unavailable" and not listener["can_apply"]
    with pytest.raises(ValueError, match="public HTTPS"):
        source.apply_connection_setup(target, LISTENER)


@respx.mock
def test_dropbox_sign_sets_callback_for_the_user(monkeypatch, public):
    source, target = bound(monkeypatch, DropboxSignSource, "dropbox_sign", {"api_key": "k"})
    respx.get(f"{SIGN_API}/account").mock(
        return_value=httpx.Response(
            200, json={"account": {"account_id": "a", "callback_url": "https://old"}}
        )
    )
    updated = respx.put(f"{SIGN_API}/account").mock(return_value=httpx.Response(200, json={}))
    (item,) = source.connection_setup(target)
    assert item["key"] == CALLBACK and item["status"] == "todo" and item["can_apply"]
    source.apply_connection_setup(target, CALLBACK)
    assert json.loads(updated.calls.last.request.content) == {"callback_url": item["value"]}


@respx.mock
def test_dropbox_sign_setup_done_when_callback_matches(monkeypatch, public):
    source, target = bound(monkeypatch, DropboxSignSource, "dropbox_sign", {"api_key": "k"})
    url = f"https://lodge.example.com/api/connectors/{target.id}/webhook"
    respx.get(f"{SIGN_API}/account").mock(
        return_value=httpx.Response(200, json={"account": {"account_id": "a", "callback_url": url}})
    )
    assert source.connection_setup(target)[0]["status"] == "done"


@respx.mock
@pytest.mark.parametrize(
    ("cls", "module", "credentials", "url", "fix"),
    [
        (
            DropboxSignSource,
            "dropbox_sign",
            {"api_key": "k"},
            f"{SIGN_API}/account",
            "Generate key",
        ),
        (DocuSignSource, "docusign", DS_CREDENTIALS, f"{DS_BASE}/envelopes", "Reconnect"),
        (
            GoogleCalendarSource,
            "google_calendar",
            {"access_token": "g"},
            "https://www.googleapis.com/calendar/v3/users/me/calendarList/primary",
            "Reconnect",
        ),
    ],
)
def test_connection_test_names_the_fix(monkeypatch, cls, module, credentials, url, fix):
    source, _ = bound(monkeypatch, cls, module, credentials)
    respx.get(url).mock(return_value=httpx.Response(401, json={}))
    ok, message = source.check_connection()
    assert not ok and fix in message
