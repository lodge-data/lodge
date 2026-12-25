from __future__ import annotations

import asyncio
import base64
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.icloud_contacts import (
    ICloudContactsConfigError,
    ICloudContactsSource,
    _parse_xml,
)
from backend.core.connectors.sources.icloud_contacts import source as icloud_source_module
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    bomb_response,
    traced_peak,
)

pytestmark = pytest.mark.unit

_CREDS = {
    "apple_id": "demo@example.com",
    "app_specific_password": "abcd-efgh-ijkl-mnop",
}
_BASE = "https://contacts.icloud.com"


def _principal_xml() -> str:
    return """<?xml version="1.0" encoding="utf-8"?>
<d:multistatus xmlns:d="DAV:">
  <d:response>
    <d:href>/</d:href>
    <d:propstat>
      <d:prop>
        <d:current-user-principal>
          <d:href>/123/principal/</d:href>
        </d:current-user-principal>
      </d:prop>
    </d:propstat>
  </d:response>
</d:multistatus>
"""


def _home_xml() -> str:
    return """<?xml version="1.0" encoding="utf-8"?>
<d:multistatus xmlns:d="DAV:" xmlns:card="urn:ietf:params:xml:ns:carddav">
  <d:response>
    <d:href>/123/principal/</d:href>
    <d:propstat>
      <d:prop>
        <card:addressbook-home-set>
          <d:href>/123/carddavhome/</d:href>
        </card:addressbook-home-set>
      </d:prop>
    </d:propstat>
  </d:response>
</d:multistatus>
"""


def _books_xml() -> str:
    return """<?xml version="1.0" encoding="utf-8"?>
<d:multistatus
  xmlns:d="DAV:"
  xmlns:card="urn:ietf:params:xml:ns:carddav"
  xmlns:cs="http://calendarserver.org/ns/">
  <d:response>
    <d:href>/123/carddavhome/card/</d:href>
    <d:propstat>
      <d:prop>
        <d:displayname>Contacts</d:displayname>
        <cs:getctag>ctag-1</cs:getctag>
        <d:resourcetype><d:collection/><card:addressbook/></d:resourcetype>
      </d:prop>
    </d:propstat>
  </d:response>
</d:multistatus>
"""


def _report_xml() -> str:
    return """<?xml version="1.0" encoding="utf-8"?>
<d:multistatus xmlns:d="DAV:" xmlns:card="urn:ietf:params:xml:ns:carddav">
  <d:response>
    <d:href>/123/carddavhome/card/contact-1.vcf</d:href>
    <d:propstat>
      <d:prop>
        <d:getetag>"etag-1"</d:getetag>
        <card:address-data><![CDATA[BEGIN:VCARD
VERSION:3.0
UID:uid-1
N:Doe;Jane;;Dr.;
FN:Dr. Jane Doe
ORG:Acme Health;Strategy
TITLE:Fractional CFO
EMAIL;TYPE=INTERNET;TYPE=WORK:jane@example.com
TEL;TYPE=CELL:+15551234567
ADR;TYPE=WORK:;;1 Main St;Chicago;IL;60601;USA
URL:https://example.com/jane
NOTE:Knows healthcare\\, finance\\nand operators
REV:2026-05-18T15:00:00Z
END:VCARD]]></card:address-data>
      </d:prop>
    </d:propstat>
  </d:response>
  <d:response>
    <d:href>/123/carddavhome/card/contact-2.vcf</d:href>
    <d:propstat>
      <d:prop>
        <d:getetag>"etag-2"</d:getetag>
        <card:address-data><![CDATA[BEGIN:VCARD
VERSION:3.0
N:Public\\;Smith;Pat;;;
FN:Pat Public-Smith
EMAIL;TYPE=HOME:pat@example.com
END:VCARD]]></card:address-data>
      </d:prop>
    </d:propstat>
  </d:response>
</d:multistatus>
"""


class _CardDavHandler:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        auth = request.headers.get("authorization")
        expected = "Basic " + base64.b64encode(b"demo@example.com:abcd-efgh-ijkl-mnop").decode()
        assert auth == expected
        route = (request.method, request.url.path)
        if route == ("PROPFIND", "/"):
            return httpx.Response(207, text=_principal_xml(), request=request)
        if route == ("PROPFIND", "/123/principal/"):
            return httpx.Response(207, text=_home_xml(), request=request)
        if route == ("PROPFIND", "/123/carddavhome/"):
            return httpx.Response(207, text=_books_xml(), request=request)
        if route == ("REPORT", "/123/carddavhome/card/"):
            return httpx.Response(207, text=_report_xml(), request=request)
        return httpx.Response(404, text=f"unexpected {route}", request=request)


def _source_with_transport(
    monkeypatch: pytest.MonkeyPatch,
    handler: _CardDavHandler,
    *,
    config: dict[str, Any] | None = None,
) -> ICloudContactsSource:
    def _client(self: ICloudContactsSource) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(handler),
            auth=(self._apple_id, self._app_password),
        )

    monkeypatch.setattr(ICloudContactsSource, "_client", _client)
    return ICloudContactsSource(
        credentials=_CREDS,
        config={"server_url": _BASE, **(config or {})},
    )


def test_icloud_contacts_registers_with_registry() -> None:
    assert SourceRegistry.get("icloud_contacts") is ICloudContactsSource


def test_spec_uses_app_specific_password_and_table_default() -> None:
    spec = ICloudContactsSource.spec()
    assert spec.connector_type == "icloud_contacts"
    assert spec.display_name == "iCloud Contacts"
    assert spec.supports_oauth is False
    assert spec.credentials_schema["required"] == ["apple_id", "app_specific_password"]
    password = spec.credentials_schema["properties"]["app_specific_password"]
    assert password["x-lodge-secret"] is True
    assert spec.config_schema["properties"]["materialize_table"]["default"] is True
    assert spec.features["protocol"] == "carddav"


def test_check_connection_discovers_contacts_addressbook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = _CardDavHandler()
    source = _source_with_transport(monkeypatch, handler)

    ok, reason = source.check_connection()

    assert ok is True
    assert reason is None
    assert [(request.method, request.url.path) for request in handler.requests] == [
        ("PROPFIND", "/"),
        ("PROPFIND", "/123/principal/"),
        ("PROPFIND", "/123/carddavhome/"),
    ]
    assert [request.headers["depth"] for request in handler.requests] == ["0", "0", "1"]


def test_contacts_stream_parses_vcards_and_accumulates_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = _CardDavHandler()
    source = _source_with_transport(monkeypatch, handler)
    stream = source.streams()[0]

    async def _collect() -> list[dict[str, Any]]:
        return [
            record.data
            async for record in stream.read_records(
                sync_mode=SyncMode.INCREMENTAL,
                stream_state={},
            )
        ]

    rows = asyncio.run(_collect())

    assert stream.name == "contacts"
    assert stream.primary_key == "contact_id"
    assert stream.emit_documents is False
    assert source.materialized_source_path(stream) == "icloud_contacts:contacts"
    assert rows[0]["contact_id"] == "uid-1"
    assert rows[1]["contact_id"]
    assert rows[1]["contact_id"] != "uid-1"
    first = rows[0]
    assert first["full_name"] == "Dr. Jane Doe"
    assert first["given_name"] == "Jane"
    assert first["family_name"] == "Doe"
    assert first["organization"] == "Acme Health / Strategy"
    assert first["job_title"] == "Fractional CFO"
    assert first["primary_email"] == "jane@example.com"
    assert "WORK" in first["email_addresses"]
    assert first["primary_phone"] == "+15551234567"
    assert first["primary_address"] == "1 Main St, Chicago, IL, 60601, USA"
    assert "healthcare, finance" in first["notes"]
    assert rows[1]["family_name"] == "Public;Smith"
    assert len(source._contacts_accumulator) == 2


def test_explicit_addressbook_url_skips_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = _CardDavHandler()
    source = _source_with_transport(
        monkeypatch,
        handler,
        config={"addressbook_url": f"{_BASE}/123/carddavhome/card/"},
    )

    contacts = source.fetch_contacts()

    assert len(contacts) == 2
    assert [(request.method, request.url.path) for request in handler.requests] == [
        ("REPORT", "/123/carddavhome/card/")
    ]


def test_preview_returns_bounded_contact_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = _CardDavHandler()
    source = _source_with_transport(monkeypatch, handler)

    preview = asyncio.run(
        source.preview_sync(session_factory=lambda: None, connector=None, streams=source.streams())
    )

    assert preview["status"] == "record_preview"
    assert preview["connector_type"] == "icloud_contacts"
    assert preview["stream_name"] == "contacts"
    assert preview["totals"]["sample_records"] == 2
    assert preview["records"][0]["title"] == "Dr. Jane Doe"
    assert "Fractional CFO" in preview["records"][0]["subtitle"]


def test_invalid_server_url_is_rejected() -> None:
    with pytest.raises(ICloudContactsConfigError, match="https"):
        ICloudContactsSource(
            credentials=_CREDS,
            config={"server_url": "http://contacts.icloud.test"},
        )


def test_non_icloud_server_url_is_rejected() -> None:
    with pytest.raises(ICloudContactsConfigError, match="iCloud Contacts"):
        ICloudContactsSource(
            credentials=_CREDS,
            config={"server_url": "https://example.com"},
        )


def test_server_url_with_userinfo_is_rejected() -> None:
    with pytest.raises(ICloudContactsConfigError, match="URL credentials"):
        ICloudContactsSource(
            credentials=_CREDS,
            config={"server_url": "https://demo:secret@contacts.icloud.com"},
        )


def test_xml_dtd_is_rejected() -> None:
    with pytest.raises(ICloudContactsConfigError, match="DTDs"):
        _parse_xml("<!DOCTYPE foo><foo />")


def test_apple_partition_carddav_host_is_allowed() -> None:
    source = ICloudContactsSource(
        credentials=_CREDS,
        config={"server_url": "https://p12-contacts.icloud.com"},
    )

    assert source._server_url == "https://p12-contacts.icloud.com/"


def test_output_kinds_follow_materialization_config() -> None:
    assert ICloudContactsSource.preview_output_kinds({"materialize_table": True}) == ("tables",)
    assert ICloudContactsSource.preview_output_kinds({"materialize_table": False}) == ("documents",)


def test_materialize_table_rejects_non_boolean() -> None:
    with pytest.raises(ICloudContactsConfigError, match="materialize_table"):
        ICloudContactsSource(
            credentials=_CREDS,
            config={"materialize_table": "false"},
        )
    with pytest.raises(ICloudContactsConfigError, match="materialize_table"):
        ICloudContactsSource.preview_output_kinds({"materialize_table": "false"})


def test_categorize_error_maps_429_to_retryable_rate_limit() -> None:
    request = httpx.Request("REPORT", f"{_BASE}/123/carddavhome/card/")
    response = httpx.Response(429, headers={"Retry-After": "11"}, request=request)

    error = ICloudContactsSource.categorize_error(
        httpx.HTTPStatusError("rate limited", request=request, response=response)
    )

    assert error.kind == ConnectorErrorKind.RATE_LIMITED.value
    assert error.retry_after == 11.0
    assert error.is_terminal is False


def _route_sync_transports(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    """Serve every sync httpx connection from ``handler``, under the source's own client."""

    def _transport(*args: Any, **kwargs: Any) -> httpx.MockTransport:
        return httpx.MockTransport(handler)

    monkeypatch.setattr(httpx, "HTTPTransport", _transport)
    monkeypatch.setattr(httpx._client, "HTTPTransport", _transport)


def test_check_connection_refuses_a_gzip_bomb_within_the_xml_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A limit well under the peak budget, so a bounded read of it is measurable.
    monkeypatch.setattr(icloud_source_module, "_MAX_XML_BYTES", 1024 * 1024)
    _route_sync_transports(
        monkeypatch,
        lambda request: bomb_response(request, asynchronous=False, status_code=207),
    )
    source = ICloudContactsSource(credentials=_CREDS, config={"server_url": _BASE})

    outcome, peak = traced_peak(source.check_connection)

    assert outcome == (False, "CardDAV response exceeded the maximum size")
    assert peak < PEAK_BUDGET_BYTES, f"peak {peak} bytes"
