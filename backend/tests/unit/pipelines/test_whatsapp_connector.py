"""WhatsApp source: connection checks, template and number sync, and callback setup."""

from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from backend.core.connectors.providers.whatsapp import client
from backend.core.connectors.providers.whatsapp.client import (
    WhatsAppError,
    normalize_phone,
    reported_phone,
    valid_signature,
    verify_token,
)
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER
from backend.core.connectors.sources.whatsapp import WhatsAppSource
from backend.tests.unit.apps.whatsapp_test_helpers import (
    APP_SECRET,
    CONFIG,
    CREDENTIALS,
    ORIGIN,
    PHONE_NUMBER_ID,
    WABA_ID,
    sign,
)

CONNECTOR = SimpleNamespace(id="7d1f6a2e-0000-4000-8000-000000000001")
CALLBACK = f"{ORIGIN}/api/connectors/{CONNECTOR.id}/whatsapp/events"


@pytest.fixture
def source():
    return WhatsAppSource(dict(CREDENTIALS), dict(CONFIG))


@pytest.fixture
def https_origin(monkeypatch):
    monkeypatch.setattr("backend.core.wopi.origin.public_origin", lambda: ORIGIN)


def test_whatsapp_is_registered_with_secret_credentials():
    spec = SourceRegistry.get("whatsapp").spec()

    secrets = spec.credentials_schema["properties"]

    assert spec.display_name == "WhatsApp Business"
    assert secrets["access_token"][SECRET_MARKER] is True
    assert secrets["app_secret"][SECRET_MARKER] is True
    assert set(spec.config_schema["required"]) == {"phone_number_id", "business_account_id"}


@pytest.mark.parametrize(
    "credentials, config, problem",
    [
        (CREDENTIALS, {**CONFIG, "phone_number_id": "abc"}, "phone number ID"),
        (CREDENTIALS, {**CONFIG, "business_account_id": ""}, "Business Account ID"),
        ({**CREDENTIALS, "app_secret": ""}, CONFIG, "app secret"),
        ({**CREDENTIALS, "access_token": "a\nb"}, CONFIG, "access token"),
    ],
)
def test_connection_refuses_incomplete_details(credentials, config, problem):
    with pytest.raises(ValueError, match=problem):
        WhatsAppSource.validate_connection(credentials, config)


def test_check_connection_requires_the_number_to_be_in_the_account(source):
    source.api.get = Mock(return_value={"data": [{"id": "111"}]})

    ok, message = source.check_connection()

    assert ok is False
    assert PHONE_NUMBER_ID in message and WABA_ID in message


@pytest.mark.asyncio
async def test_templates_follow_metas_paging_to_the_end(source):
    following = f"https://graph.facebook.com/v27.0/{WABA_ID}/message_templates?after=QVFI"
    source.api.get = Mock(
        side_effect=[
            {"data": [{"id": "1", "name": "reminder"}], "paging": {"next": following}},
            {"data": [{"id": "2", "name": "follow_up"}], "paging": {}},
        ]
    )

    rows = [row async for row in source.records("message_templates")]

    assert [row["name"] for row in rows] == ["reminder", "follow_up"]
    first = urlsplit(source.api.get.call_args_list[0].args[0])
    assert first.path == f"/v27.0/{WABA_ID}/message_templates"
    assert "components" in parse_qs(first.query)["fields"][0]
    assert source.api.get.call_args_list[1].args[0] == following


def test_meta_paging_cannot_send_the_token_elsewhere(source):
    assert source.api.authorizes(f"https://graph.facebook.com/v27.0/{WABA_ID}/phone_numbers")
    assert not source.api.authorizes("https://evil.example/v27.0/x")
    assert not source.api.authorizes("https://graph.facebook.com/v1.0/x")


def _graph(answers):
    """A stand-in for graph_request answering each (method, path) from ``answers``."""
    return Mock(side_effect=lambda method, path, token, **kwargs: answers[(method, path)])


def test_setup_is_done_when_meta_already_sends_this_number_to_lodge(
    source, monkeypatch, https_origin
):
    graph = _graph(
        {
            ("GET", PHONE_NUMBER_ID): {"webhook_configuration": {"phone_number": CALLBACK}},
            ("GET", f"{WABA_ID}/subscribed_apps"): {"data": [{"whatsapp_business_api_data": {}}]},
        }
    )
    monkeypatch.setattr("backend.core.connectors.sources.whatsapp.graph_request", graph)

    [item] = source.connection_setup(CONNECTOR)

    assert item["status"] == "done"
    assert item["value"] == CALLBACK
    assert verify_token(APP_SECRET, CONNECTOR.id) in item["instructions"]


def test_setup_is_todo_when_the_app_default_points_elsewhere(source, monkeypatch, https_origin):
    graph = _graph(
        {
            ("GET", PHONE_NUMBER_ID): {
                "webhook_configuration": {"application": "https://other.example/hook"}
            },
            ("GET", f"{WABA_ID}/subscribed_apps"): {"data": [{}]},
        }
    )
    monkeypatch.setattr("backend.core.connectors.sources.whatsapp.graph_request", graph)

    [item] = source.connection_setup(CONNECTOR)

    assert item["status"] == "todo"


def test_setup_is_unavailable_off_public_https(source, monkeypatch):
    monkeypatch.setattr("backend.core.wopi.origin.public_origin", lambda: "http://localhost")

    [item] = source.connection_setup(CONNECTOR)

    assert item["status"] == "unavailable"
    assert item["can_apply"] is False


def test_apply_subscribes_the_account_then_points_the_number_at_lodge(
    source, monkeypatch, https_origin
):
    graph = _graph(
        {
            ("GET", PHONE_NUMBER_ID): {"webhook_configuration": {}},
            ("GET", f"{WABA_ID}/subscribed_apps"): {"data": []},
            ("POST", f"{WABA_ID}/subscribed_apps"): {"success": True},
            ("POST", PHONE_NUMBER_ID): {"success": True},
        }
    )
    monkeypatch.setattr("backend.core.connectors.sources.whatsapp.graph_request", graph)

    source.apply_connection_setup(CONNECTOR, "incoming_messages")

    posts = [c for c in graph.call_args_list if c.args[0] == "POST"]
    assert [c.args[1] for c in posts] == [f"{WABA_ID}/subscribed_apps", PHONE_NUMBER_ID]
    assert posts[1].kwargs["body"] == {
        "webhook_configuration": {
            "override_callback_uri": CALLBACK,
            "verify_token": verify_token(APP_SECRET, CONNECTOR.id),
        }
    }


def test_apply_reports_metas_refusal_in_plain_words(source, monkeypatch, https_origin):
    def refuse(method, path, token, **kwargs):
        raise WhatsAppError("Meta rejected the access token.", status_code=401)

    monkeypatch.setattr("backend.core.connectors.sources.whatsapp.graph_request", refuse)

    with pytest.raises(ValueError, match="access token"):
        source.apply_connection_setup(CONNECTOR, "incoming_messages")


def test_signature_and_phone_helpers():
    body = b'{"object":"whatsapp_business_account"}'

    assert valid_signature(APP_SECRET, body, sign(body))
    assert not valid_signature(APP_SECRET, body, sign(body, "b" * 32))
    assert not valid_signature(APP_SECRET, body, sign(body).removeprefix("sha256="))
    assert normalize_phone("+1 650-555-1234") == "+16505551234"
    assert normalize_phone("+1 (650) 555.1234") == "+16505551234"
    assert reported_phone("16505551234") == "+16505551234"
    for missing_plus_or_garbage in ("16505551234", "hello"):
        with pytest.raises(ValueError):
            normalize_phone(missing_plus_or_garbage)


@pytest.mark.parametrize(
    "status, payload, sent, phrase",
    [
        (400, {"error": {"code": 131047}}, False, "24 hours"),
        (400, {"error": {"code": 131026}}, False, "could not deliver"),
        (401, {"error": {"code": 190}}, False, "access token"),
        (500, {"error": {"message": "Service unavailable"}}, True, "Service unavailable"),
    ],
)
def test_graph_errors_say_what_happened_and_whether_meta_acted(status, payload, sent, phrase):
    error = client._graph_error(status, payload)

    assert phrase in str(error)
    assert error.request_sent is sent
