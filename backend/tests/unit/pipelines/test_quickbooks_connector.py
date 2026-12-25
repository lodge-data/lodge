"""QuickBooks API boundaries: complete reads, safe updates, company isolation."""

import uuid
from unittest.mock import Mock

import pytest

from backend.core.connectors.providers.quickbooks.client import (
    QuickBooksClient,
    QuickBooksError,
    company_identity,
)
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.quickbooks import QuickBooksSource


def client():
    return QuickBooksClient(
        session_factory=Mock(),
        connector_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
    )


@pytest.mark.parametrize("realm", [None, "", "../other", "123/../../", "abc"])
def test_company_identity_rejects_paths(realm):
    with pytest.raises(QuickBooksError):
        company_identity({"realm_id": realm})


def test_query_only_accepts_registered_entities():
    c = client()
    c.request = Mock()
    with pytest.raises(QuickBooksError):
        c.query_page("Account WHERE Id > '0'")
    c.request.assert_not_called()


@pytest.mark.parametrize("payload", [{"Id": "1"}, {"SyncToken": "2"}, {"Id": "1", "SyncToken": ""}])
def test_update_never_fetches_a_new_token_to_overwrite_a_conflict(payload):
    c = client()
    c.request = Mock()
    with pytest.raises(QuickBooksError):
        c.write("Purchase", "update", payload, str(uuid.uuid4()))
    c.request.assert_not_called()


def test_write_retains_reviewed_version_and_retry_identity():
    c = client()
    c.request = Mock(return_value={"Purchase": {"Id": "1", "SyncToken": "4"}})
    request_id = str(uuid.uuid4())
    record = {"Id": "1", "SyncToken": "3", "sparse": True, "PrivateNote": "Reviewed"}
    assert c.write("Purchase", "update", record, request_id)["Id"] == "1"
    c.request.assert_called_once_with(
        "POST", "purchase", params={"requestid": request_id}, body=record
    )


@pytest.mark.asyncio
async def test_read_paginates_without_truncating_nested_lines():
    source = QuickBooksSource({"realm_id": "123"}, {"entities": ["Purchase"]})
    nested = [{"Description": "Receipt line " + str(i)} for i in range(2000)]
    first = [{"Id": str(i), "Line": nested if i == 0 else []} for i in range(1000)]
    source.client = Mock()
    source.client.query_page.side_effect = [first, [{"Id": "1000", "Line": []}]]
    records = [r async for r in source.streams()[0].read_records(SyncMode.FULL_REFRESH)]
    assert len(records) == 1001
    import json

    assert json.loads(records[0].data["Line"]) == nested
    assert source.client.query_page.call_args_list[1].args == ("Purchase", 1001)


@pytest.mark.asyncio
async def test_cancel_stops_before_next_provider_request():
    source = QuickBooksSource({"realm_id": "123"}, {})
    source.client = Mock()
    source.set_cancel_checker(lambda: True)
    with pytest.raises(QuickBooksError, match="cancelled"):
        _ = [r async for r in source.streams()[0].read_records(SyncMode.FULL_REFRESH)]
    source.client.query_page.assert_not_called()


def test_intuit_oauth_uses_basic_auth_without_pkce(monkeypatch):
    monkeypatch.setattr(
        "backend.core.connectors.oauth.platform_apps.platform_app_credentials", lambda _: None
    )
    import base64
    from urllib.parse import parse_qs, urlparse

    import httpx

    from backend.config import settings
    from backend.core.connectors.oauth.flow import (
        build_authorize_url,
        exchange_code_for_credentials,
    )
    from backend.core.connectors.oauth.providers import QUICKBOOKS_OAUTH

    monkeypatch.setattr(settings, "quickbooks_client_id", "client")
    monkeypatch.setattr(settings, "quickbooks_client_secret", "secret")
    url = build_authorize_url(QUICKBOOKS_OAUTH, "https://lodge.test/callback", "state", "challenge")
    assert "code_challenge" not in parse_qs(urlparse(url).query)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"access_token": "access", "refresh_token": "refresh"})

    original = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs)
    )
    exchange_code_for_credentials(
        QUICKBOOKS_OAUTH, "code", "verifier", "https://lodge.test/callback"
    )
    sent = requests[0]
    assert sent.headers["authorization"] == "Basic " + base64.b64encode(b"client:secret").decode()
    fields = parse_qs(sent.content.decode())
    assert fields["code"] == ["code"]
    assert not {"client_secret", "client_id", "code_verifier"}.intersection(fields)


def test_cancellation_after_token_refresh_prevents_http_write(monkeypatch):
    from backend.core.connectors.writers import ConnectorWriteCancelled

    c = client()
    c._authorization = Mock(
        return_value=("https://quickbooks.api.intuit.com/v3/company/123", "token")
    )
    c.before_write = Mock(side_effect=ConnectorWriteCancelled("cancelled"))
    http = Mock()
    monkeypatch.setattr("httpx.Client", http)
    with pytest.raises(ConnectorWriteCancelled):
        c.write("Vendor", "create", {"DisplayName": "Supplier"}, str(uuid.uuid4()))
    c._authorization.assert_called_once()
    http.assert_not_called()


@pytest.mark.parametrize(
    "status,code", [(400, "2010"), (400, "4000"), (200, "5030"), (400, "5020"), (400, "6190")]
)
def test_provider_faults_keep_complete_diagnostics_and_support_reference(
    monkeypatch, caplog, status, code
):
    import httpx

    c = client()
    c._authorization = Mock(
        return_value=("https://quickbooks.api.intuit.com/v3/company/123", "test-token")
    )
    detail = "Complete provider detail " + "x" * 2000
    payload = {
        "Fault": {
            "type": "ValidationFault",
            "Error": [{"code": code, "Message": "Rejected", "Detail": detail}],
        }
    }
    original = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: original(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    status, json=payload, headers={"Intuit_Tid": "trace-123"}
                )
            ),
            **kwargs,
        ),
    )
    with caplog.at_level("INFO"), pytest.raises(QuickBooksError) as caught:
        c.query_page("Class")
    assert caught.value.response == payload
    assert caught.value.intuit_tid == "trace-123"
    assert caught.value.codes == {code}
    assert detail in str(caught.value)
    assert "trace-123" in caplog.text
    assert "test-token" not in caplog.text
    source = QuickBooksSource({"realm_id": "123"}, {"entities": ["Class"]})
    error = source.categorize_error(caught.value)
    assert error.is_terminal
    assert error.kind == (
        "permission_drift" if code in {"5020", "5030", "6190"} else "config_invalid"
    )


def test_downgrade_blocks_write_and_upgrade_can_retry_same_request(monkeypatch):
    import httpx

    c = client()
    c._authorization = Mock(
        return_value=("https://quickbooks.api.intuit.com/v3/company/123", "test-token")
    )
    responses = iter(
        [
            httpx.Response(
                400,
                json={"Fault": {"Error": [{"code": "5030", "Message": "Feature Not Supported"}]}},
                headers={"intuit_tid": "downgrade"},
            ),
            httpx.Response(200, json={"Class": {"Id": "42", "Name": "Operations"}}),
        ]
    )
    original = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: original(
            transport=httpx.MockTransport(lambda req: next(responses)), **kwargs
        ),
    )
    key = str(uuid.uuid4())
    with pytest.raises(QuickBooksError, match="subscription.*Existing Lodge records are preserved"):
        c.write("Class", "create", {"Name": "Operations"}, key)
    assert c.write("Class", "create", {"Name": "Operations"}, key)["Id"] == "42"


@pytest.mark.parametrize(
    "status,kind,terminal",
    [
        (429, "rate_limited", False),
        (503, "upstream_5xx", False),
        (401, "auth_revoked", True),
        (403, "permission_drift", True),
    ],
)
def test_provider_failure_retry_classification(status, kind, terminal):
    source = QuickBooksSource({"realm_id": "123"}, {})
    error = source.categorize_error(QuickBooksError("Rejected", status_code=status, retry_after=37))
    assert (error.kind, error.is_terminal, error.retry_after) == (kind, terminal, 37)


def test_malformed_response_keeps_complete_body_and_trace(monkeypatch):
    import httpx

    c = client()
    c._authorization = Mock(
        return_value=("https://quickbooks.api.intuit.com/v3/company/123", "test-token")
    )
    body = "invalid response " + "x" * 2000
    original = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: original(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(503, text=body, headers={"intuit_tid": "trace-body"})
            ),
            **kwargs,
        ),
    )
    with pytest.raises(QuickBooksError) as caught:
        c.query_page("Account")
    assert caught.value.diagnostics()["response"] == {"body": body}
    assert caught.value.diagnostics()["intuit_tid"] == "trace-body"


@pytest.mark.parametrize(
    "payload,write",
    [
        ({}, False),
        ({"QueryResponse": {"Account": [{"Name": "No ID"}]}}, False),
        ({"Vendor": {"DisplayName": "No ID"}}, True),
    ],
)
def test_malformed_success_schema_retains_response_and_trace(monkeypatch, payload, write):
    import httpx

    c = client()
    c._authorization = Mock(
        return_value=("https://quickbooks.api.intuit.com/v3/company/123", "test-token")
    )
    original = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: original(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json=payload, headers={"intuit_tid": "bad-schema"})
            ),
            **kwargs,
        ),
    )
    with pytest.raises(QuickBooksError) as caught:
        if write:
            c.write("Vendor", "create", {"DisplayName": "One"}, str(uuid.uuid4()))
        else:
            c.query_page("Account")
    assert caught.value.response == payload
    assert caught.value.intuit_tid == "bad-schema"
    assert caught.value.status_code == 200
