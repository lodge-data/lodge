"""Registered iCloud Contacts connector source."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, ClassVar, Optional
from urllib.parse import urljoin

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import httpx_request_with_retries
from backend.core.connectors.sources.icloud_contacts.carddav import (
    _ADDRESSBOOK_HOME_BODY,
    _ADDRESSBOOK_QUERY_BODY,
    _CURRENT_USER_PRINCIPAL_BODY,
    _LIST_ADDRESSBOOKS_BODY,
    _addressbooks_from_multistatus,
    _contacts_from_multistatus,
    _parse_xml,
    _select_addressbook,
    _xml_text_at,
)
from backend.core.connectors.sources.icloud_contacts.config import (
    _CARD_NS,
    _DAV_NS,
    _DEFAULT_MAX_CONTACTS,
    _DEFAULT_SERVER_URL,
    _MAX_XML_BYTES,
    _PREVIEW_CONTACT_LIMIT,
    _TIMEOUT_SECONDS,
    _USER_AGENT,
    ICloudContactsAuthError,
    ICloudContactsConfigError,
    _AddressBook,
    _normalize_https_url,
    _parse_bool,
    _parse_max_contacts,
    _parse_optional_string,
    _parse_optional_url,
    _parse_required_string,
)
from backend.core.connectors.sources.icloud_contacts.spec import icloud_contacts_config_spec
from backend.core.connectors.sources.icloud_contacts.stream import ICloudContactsStream
from backend.core.connectors.sources.icloud_contacts.vcard import (
    _contact_preview_subtitle,
    _vcard_to_contact_row,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.io.http_body import BodyTooLargeError, BoundedBodyTransport

logger = logging.getLogger(__name__)


@SourceRegistry.register
class ICloudContactsSource(Source):
    """Read-only iCloud Contacts CardDAV source."""

    connector_type: ClassVar[str] = "icloud_contacts"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["addressbook_url", "addressbook_name"]
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return (
            ("tables",)
            if _parse_bool(
                config.get("materialize_table"),
                field_name="materialize_table",
                default=True,
            )
            else ("documents",)
        )

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        del config
        return ["iCloud Contacts"]

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._apple_id = _parse_required_string(credentials.get("apple_id"), "apple_id")
        self._app_password = _parse_required_string(
            credentials.get("app_specific_password"),
            "app_specific_password",
        )
        self._server_url = _normalize_https_url(
            config.get("server_url") or _DEFAULT_SERVER_URL,
            field_name="server_url",
        )
        self._addressbook_url = _parse_optional_url(
            config.get("addressbook_url"),
            base_url=self._server_url,
            field_name="addressbook_url",
        )
        self._addressbook_name = _parse_optional_string(
            config.get("addressbook_name"),
            field_name="addressbook_name",
        )
        self._max_contacts = _parse_max_contacts(config.get("max_contacts", _DEFAULT_MAX_CONTACTS))
        self._materialize_table = _parse_bool(
            config.get("materialize_table"),
            field_name="materialize_table",
            default=True,
        )
        self._contacts_accumulator: list[dict[str, Any]] = []
        self._last_fetch_truncated = False
        self._last_addressbook: _AddressBook | None = None

    def check_connection(self) -> tuple[bool, Optional[str]]:
        try:
            addressbook = self._resolve_addressbook()
            if not addressbook.url:
                return False, "No iCloud Contacts address book found"
        except Exception as exc:  # noqa: BLE001 - Source contract: never raise
            error = self.categorize_error(exc)
            return False, error.message or str(exc)
        return True, None

    def streams(self) -> list[Stream]:
        return [ICloudContactsStream(source=self)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        if not self._materialize_table:
            return None
        return f"icloud_contacts:{stream.name}"

    def finalize_sync(
        self,
        *,
        session_factory: Any,
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        if not self._materialize_table:
            self._contacts_accumulator.clear()
            return {}

        records = list(self._contacts_accumulator)
        self._contacts_accumulator.clear()
        if not records:
            return {"icloud_contacts": {"tables": [], "contacts": 0}}

        import pandas as pd

        from backend.core.tables.ingestion.core import create_table_from_dataframe

        source_path = "icloud_contacts:contacts"
        df = pd.DataFrame(records)
        with session_factory() as session:
            dt = create_table_from_dataframe(
                session=session,
                project_id=connector.project_id,
                display_name="iCloud Contacts",
                df=df,
                source_filename=source_path,
                connector_config_id=connector.id,
                source_path=source_path,
                materialization_context={
                    "producer": "connector",
                    "connector_type": self.connector_type,
                    "stream_name": "contacts",
                    "addressbook_url": self._last_addressbook.url
                    if self._last_addressbook
                    else None,
                },
            )
            if dt.pk_columns != ["contact_id"]:
                dt.pk_columns = ["contact_id"]
                session.add(dt)
                session.commit()
            table_id = str(dt.id)

        logger.info(
            "iCloud Contacts finalize_sync: connector=%s materialized %d contacts",
            connector.id,
            len(records),
        )
        return {
            "icloud_contacts": {
                "tables": [
                    {
                        "id": table_id,
                        "stream_name": "contacts",
                        "rows": len(records),
                        "mode": "snapshot",
                        "truncated": self._last_fetch_truncated,
                    }
                ],
                "contacts": len(records),
                "truncated": self._last_fetch_truncated,
            }
        }

    async def preview_sync(
        self,
        *,
        session_factory: Any,
        connector: Any,
        streams: list[Stream],
    ) -> dict[str, Any]:
        del session_factory, connector, streams
        contacts = await asyncio.to_thread(self.fetch_contacts, limit=_PREVIEW_CONTACT_LIMIT)
        warnings: list[str] = []
        if self._last_fetch_truncated:
            warnings.append(
                f"Preview is capped at {_PREVIEW_CONTACT_LIMIT} contacts; sync is capped at "
                f"{self._max_contacts} contacts."
            )
        addressbook = self._last_addressbook
        return {
            "status": "record_preview",
            "connector_type": self.connector_type,
            "stream_name": "contacts",
            "query": {
                "server_url": self._server_url,
                "addressbook_url": addressbook.url if addressbook else self._addressbook_url,
                "addressbook_name": addressbook.display_name if addressbook else None,
                "max_contacts": self._max_contacts,
                "materialize_table": self._materialize_table,
            },
            "totals": {
                "records_found": len(contacts),
                "records_to_process": len(contacts),
                "records_to_skip": 0,
                "sample_records": len(contacts),
                "context_label": "Address book",
                "context_count": 1 if addressbook else 0,
                "context_note": addressbook.display_name if addressbook else "contacts",
            },
            "records": [
                {
                    "id": contact["contact_id"],
                    "title": contact["full_name"] or contact["primary_email"] or "Unnamed contact",
                    "subtitle": _contact_preview_subtitle(contact),
                    "stream_name": "contacts",
                }
                for contact in contacts
            ],
            "warnings": warnings,
        }

    def fetch_contacts(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        addressbook = self._resolve_addressbook()
        cards = self._fetch_addressbook_cards(addressbook.url)
        max_rows = self._max_contacts if limit is None else min(limit, self._max_contacts)
        contacts: list[dict[str, Any]] = []
        self._last_fetch_truncated = False
        for card in cards:
            if len(contacts) >= max_rows:
                self._last_fetch_truncated = True
                break
            row = _vcard_to_contact_row(
                card.vcard,
                href=card.href,
                etag=card.etag,
                addressbook_url=addressbook.url,
            )
            contacts.append(row)
        return contacts

    @classmethod
    def spec(cls) -> ConfigSpec:
        return icloud_contacts_config_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, ICloudContactsAuthError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.AUTH_REVOKED,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, ICloudContactsConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(
                exc,
                status_401=ConnectorErrorKind.AUTH_REVOKED,
                status_403=ConnectorErrorKind.AUTH_REVOKED,
                status_404=ConnectorErrorKind.CONFIG_INVALID,
                extra_4xx_overrides={
                    405: ConnectorErrorKind.CONFIG_INVALID,
                    409: ConnectorErrorKind.CONFIG_INVALID,
                    422: ConnectorErrorKind.CONFIG_INVALID,
                },
            )
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )

    def _resolve_addressbook(self) -> _AddressBook:
        if self._addressbook_url:
            addressbook = _AddressBook(url=self._addressbook_url, display_name="Contacts")
            self._last_addressbook = addressbook
            return addressbook

        with self._client() as client:
            principal_xml = self._dav_request(
                client,
                "PROPFIND",
                self._server_url,
                depth="0",
                body=_CURRENT_USER_PRINCIPAL_BODY,
            )
            principal_href = _xml_text_at(
                _parse_xml(principal_xml),
                f".//{{{_DAV_NS}}}current-user-principal/{{{_DAV_NS}}}href",
            )
            if not principal_href:
                raise ICloudContactsConfigError("CardDAV principal discovery returned no href")

            home_xml = self._dav_request(
                client,
                "PROPFIND",
                self._url_from_href(principal_href),
                depth="0",
                body=_ADDRESSBOOK_HOME_BODY,
            )
            home_href = _xml_text_at(
                _parse_xml(home_xml),
                f".//{{{_CARD_NS}}}addressbook-home-set/{{{_DAV_NS}}}href",
            )
            if not home_href:
                raise ICloudContactsConfigError("CardDAV account returned no addressbook home")

            books_xml = self._dav_request(
                client,
                "PROPFIND",
                self._url_from_href(home_href),
                depth="1",
                body=_LIST_ADDRESSBOOKS_BODY,
            )
        books = _addressbooks_from_multistatus(
            _parse_xml(books_xml),
            base_url=self._server_url,
        )
        if not books:
            raise ICloudContactsConfigError("No CardDAV address books were found")
        selected = _select_addressbook(books, self._addressbook_name)
        self._last_addressbook = selected
        return selected

    def _fetch_addressbook_cards(self, addressbook_url: str) -> list[Any]:
        with self._client() as client:
            report_xml = self._dav_request(
                client,
                "REPORT",
                addressbook_url,
                depth="1",
                body=_ADDRESSBOOK_QUERY_BODY,
            )
        return _contacts_from_multistatus(_parse_xml(report_xml))

    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=_TIMEOUT_SECONDS,
            auth=(self._apple_id, self._app_password),
            headers={"User-Agent": _USER_AGENT},
            # Bodies are decoded within the XML cap, so a compressed reply from
            # the configured CardDAV server cannot inflate past it in memory.
            transport=BoundedBodyTransport(_MAX_XML_BYTES),
        )

    def _dav_request(
        self,
        client: httpx.Client,
        method: str,
        url: str,
        *,
        depth: str,
        body: str,
    ) -> str:
        try:
            response = httpx_request_with_retries(
                client,
                method,
                url,
                headers={
                    "Accept": "application/xml, text/xml, */*",
                    "Content-Type": "application/xml; charset=utf-8",
                    "Depth": depth,
                },
                content=body.encode("utf-8"),
            )
        except BodyTooLargeError as exc:
            raise ICloudContactsConfigError("CardDAV response exceeded the maximum size") from exc
        if response.status_code in {401, 403}:
            raise ICloudContactsAuthError(
                "iCloud rejected the Apple Account email or app-specific password"
            )
        response.raise_for_status()
        content = response.content
        if len(content) > _MAX_XML_BYTES:
            raise ICloudContactsConfigError("CardDAV response exceeded the maximum size")
        return content.decode(response.encoding or "utf-8", errors="replace")

    def _url_from_href(self, href: str) -> str:
        return _normalize_https_url(urljoin(self._server_url, href), field_name="CardDAV href")
