"""Gmail connector implemented against Google's native Gmail REST API."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any, ClassVar, cast
from urllib.parse import quote

import requests

from backend.core.connectors.oauth.flow import (
    OAuthFlowError,
    access_token_from_credentials,
)
from backend.core.connectors.oauth.providers import GMAIL_OAUTH
from backend.core.connectors.sources.base import (
    SourceOutputKind,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.errors import ConnectorError, ConnectorErrorKind
from backend.core.connectors.sources.gmail.config import (
    _CONFIG_SCHEMA as GMAIL_CONFIG_SCHEMA,
)
from backend.core.connectors.sources.gmail.config import (
    _CREDENTIALS_SCHEMA as GMAIL_CREDENTIALS_SCHEMA,
)
from backend.core.connectors.sources.gmail.config import (
    _GMAIL_BASE,
    _PREVIEW_THREAD_LIMIT,
    _THREAD_PAGE_SIZE,
    SYNC_SCOPE_OUTBOX_THREADS,
    _json_list,
    _parse_bool,
    _parse_int_or_default,
    _parse_label_ids,
    _parse_max_threads,
    _parse_optional_string,
    _parse_sync_scope,
)
from backend.core.connectors.sources.gmail.documents import (
    _thread_document_record,
    _thread_subtitle,
)
from backend.core.connectors.sources.gmail.errors import (
    _gmail_api_disabled_message,
    _google_error_message,
    _google_error_payload,
    _is_gmail_api_disabled,
    _is_insufficient_scope,
)
from backend.core.connectors.sources.gmail.messages import (
    GMAIL_MESSAGES_DISPLAY_NAME,
    GmailMessageTable,
)
from backend.core.connectors.sources.gmail.outbox_scope import (
    OutboxTargets,
    load_project_outbox_targets,
    preview_outbox_sync,
    read_outbox_records,
)
from backend.core.connectors.sources.google_errors import is_google_rate_limited
from backend.core.connectors.sources.http_json import (
    HttpJsonSource,
    HttpJsonStream,
    HttpJsonStreamSpec,
    JsonDict,
)
from backend.core.connectors.sources.registry import SourceRegistry


class GmailAuthError(RuntimeError):
    """Raised when Gmail credentials cannot produce an access token."""


class GmailLabelsUnreadable(RuntimeError):
    """Every label chosen for this connection is gone from the mailbox."""


SKIPPED_KIND = "Gmail label"
SKIPPED_REASON = (
    "It was deleted from this mailbox. Remove it from this connection's labels, "
    "or create the label again."
)


class GmailThreadStream(HttpJsonStream):
    """List every matching Gmail thread, then hydrate each one.

    Each thread becomes one readable document, and each of its messages one
    row of the messages table.
    """

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: dict[str, Any] | None = None,
    ) -> AsyncIterator[StreamRecord]:
        source = cast(GmailSource, self._source)
        await asyncio.to_thread(source.skip_missing_labels)
        if source._sync_scope == SYNC_SCOPE_OUTBOX_THREADS:
            async for record in read_outbox_records(
                source, build_document_record=_thread_document_record
            ):
                yield record
            return
        self._spec = source._threads_stream_spec()
        async for record in super().read_records(sync_mode, stream_state):
            thread_id = record.data.get("id")
            if not thread_id:
                yield record
                continue
            thread = await asyncio.to_thread(source.fetch_thread, str(thread_id))
            source.messages.add_thread(thread)
            if source.messages.full:
                await asyncio.to_thread(source.messages.flush)
            yield StreamRecord(data=_thread_document_record(thread, fallback=record.data))


@SourceRegistry.register
class GmailSource(HttpJsonSource):
    connector_type = "gmail"
    OUTPUT_KINDS: ClassVar[tuple[SourceOutputKind, ...]] = ("documents", "tables")
    SCOPE_FIELDS: ClassVar[list[str]] = ["sync_scope", "label_ids", "query"]
    _DISPLAY_NAME = "Gmail"
    _DOCUMENTATION_URL = "https://developers.google.com/gmail/api/auth/scopes"
    _OAUTH_PROVIDER_KEY = "gmail"
    _CHECK_STREAM = "labels"
    _CONFIG_SCHEMA: ClassVar[dict] = GMAIL_CONFIG_SCHEMA
    _CREDENTIALS_SCHEMA: ClassVar[dict] = GMAIL_CREDENTIALS_SCHEMA
    _LABELS_STREAM = HttpJsonStreamSpec(
        name="labels",
        method="GET",
        url=f"{_GMAIL_BASE}/labels",
        record_path=("labels",),
        primary_key="id",
    )
    _THREADS_STREAM = HttpJsonStreamSpec(
        name="threads",
        method="GET",
        url=f"{_GMAIL_BASE}/threads",
        record_path=("threads",),
        primary_key="id",
        page_size_param="maxResults",
        page_size=_THREAD_PAGE_SIZE,
        cursor_param="pageToken",
        next_cursor_field="nextPageToken",
    )
    _STREAMS = (_LABELS_STREAM, _THREADS_STREAM)

    def __init__(self, credentials: dict, config: dict) -> None:
        super().__init__(credentials, config)
        self._access_token: str | None = None
        self._sync_scope = _parse_sync_scope(config.get("sync_scope"))
        self._query = _parse_optional_string(config.get("query"), field_name="query")
        self._label_ids = _parse_label_ids(config.get("label_ids"))
        self._include_spam_trash = _parse_bool(
            config.get("include_spam_trash", False),
            field_name="include_spam_trash",
        )
        self._max_threads = _parse_max_threads(config.get("max_threads"))
        self.messages = GmailMessageTable()
        self._session_factory: Any = None
        self._runtime_connector: Any = None

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> list[str]:
        del config
        return [GMAIL_MESSAGES_DISPLAY_NAME]

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            self._fetch_page(self._stream_spec(self._CHECK_STREAM), cursor=None)
        except Exception as exc:  # noqa: BLE001 - Source contract: never raise
            error = self.categorize_error(exc)
            return False, error.message or str(exc)
        return True, None

    def streams(self) -> list[Stream]:
        return [GmailThreadStream(source=self, spec=self._threads_stream_spec())]

    def skip_missing_labels(self, labels_payload: JsonDict | None = None) -> None:
        """Query only the chosen labels the mailbox still has.

        Gmail answers a threads query that names a deleted label with HTTP 400
        "Invalid label", which would stop every other label from syncing.
        Threads already synced from a deleted label stay in the table.
        ``labels_payload`` is a labels listing the caller already fetched.
        """
        if not self._label_ids:
            return
        payload = labels_payload
        if payload is None:
            payload = self._fetch_page(self._labels_stream_spec(), cursor=None)
        existing = {
            label.get("id")
            for label in _json_list(payload.get("labels"))
            if isinstance(label, dict)
        }
        for label_id in self._label_ids:
            if label_id not in existing:
                self.skipped_items.add(SKIPPED_KIND, label_id, SKIPPED_REASON)
        self.skipped_items.fail_if_all_skipped(self._label_ids, GmailLabelsUnreadable)
        self._label_ids = [label_id for label_id in self._label_ids if label_id in existing]

    def fetch_thread(self, thread_id: str) -> dict[str, Any]:
        return self._fetch_page(self._thread_detail_spec(thread_id), cursor=None)

    def fetch_thread_or_none(self, thread_id: str) -> dict[str, Any] | None:
        try:
            return self.fetch_thread(thread_id)
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                return None
            raise

    def load_outbox_targets(self) -> OutboxTargets:
        if self._session_factory is None or self._runtime_connector is None:
            raise RuntimeError("Gmail outbox_threads scope requires a bound connector runtime")
        return load_project_outbox_targets(
            self._session_factory,
            project_id=self._runtime_connector.project_id,
            tenant_id=getattr(self._runtime_connector, "tenant_id", None),
            connector_id=getattr(self._runtime_connector, "id", None),
        )

    def _fetch_page(self, stream_spec: HttpJsonStreamSpec, *, cursor: str | None) -> JsonDict:
        """One Gmail page, backing off while Google enforces its per-user quota.

        Reading a whole mailbox fires one ``threads.list`` per page and one
        ``threads.get`` per thread, which can exceed the per-minute quota
        partway through a sync. Waiting it out is the fix; failing the sync
        would drop every remaining thread.
        """
        for delay in _RATE_LIMIT_BACKOFF_SECONDS:
            try:
                return super()._fetch_page(stream_spec, cursor=cursor)
            except requests.HTTPError as exc:
                if not _is_rate_limited_response(exc):
                    raise
                time.sleep(delay)
        return super()._fetch_page(stream_spec, cursor=cursor)

    def finalize_sync(
        self, *, session_factory: Any, connector: Any, processed_document_ids: list[Any]
    ) -> dict[str, Any]:
        del session_factory, connector, processed_document_ids
        self.messages.flush()
        table = self.messages.summary()
        return {self.connector_type: {"tables": [table] if table else []}}

    async def preview_sync(
        self,
        *,
        session_factory: Any,
        connector: Any,
        streams: list[Any],
    ) -> dict[str, Any]:
        del streams
        if session_factory is not None and connector is not None:
            self._session_factory = session_factory
            self._runtime_connector = connector

        labels_payload = await asyncio.to_thread(
            self._fetch_page,
            self._labels_stream_spec(),
            cursor=None,
        )
        self.skip_missing_labels(labels_payload)
        labels = _json_list(labels_payload.get("labels"))
        warnings = [skipped.message for skipped in self.skipped_items]

        if self._sync_scope == SYNC_SCOPE_OUTBOX_THREADS:
            return await preview_outbox_sync(
                self,
                labels=labels,
                warnings=warnings,
                thread_subtitle=_thread_subtitle,
            )

        threads_payload = await asyncio.to_thread(
            self._fetch_page,
            self._threads_stream_spec(max_records=_PREVIEW_THREAD_LIMIT),
            cursor=None,
        )
        threads = _json_list(threads_payload.get("threads"))
        records_found = _parse_int_or_default(
            threads_payload.get("resultSizeEstimate"),
            default=len(threads),
        )
        records_to_process = (
            records_found if self._max_threads is None else min(records_found, self._max_threads)
        )
        records_to_skip = max(0, records_found - records_to_process)
        if records_to_skip:
            warnings.append(
                f"Gmail estimates {records_found:,} matching threads; the Thread limit setting "
                f"reads only the first {self._max_threads:,} per sync. Clear Thread limit to "
                "read every matching thread."
            )

        return {
            "status": "record_preview",
            "connector_type": self.connector_type,
            "stream_name": "threads",
            "query": {
                "sync_scope": self._sync_scope,
                "query": self._query,
                "label_ids": self._label_ids,
                "include_spam_trash": self._include_spam_trash,
                "max_threads": self._max_threads,
            },
            "totals": {
                "records_found": records_found,
                "records_to_process": records_to_process,
                "records_to_skip": records_to_skip,
                "sample_records": len(threads),
                "labels_found": len(labels),
            },
            "records": [
                {
                    "id": str(thread.get("id") or ""),
                    "title": str(thread.get("snippet") or thread.get("id") or "Gmail thread"),
                    "subtitle": _thread_subtitle(thread),
                    "stream_name": "threads",
                }
                for thread in threads
                if isinstance(thread, dict)
            ],
            "warnings": warnings,
        }

    def _stream_spec(self, name: str) -> HttpJsonStreamSpec:
        if name == "labels":
            return self._labels_stream_spec()
        if name == "threads":
            return self._threads_stream_spec()
        raise LookupError(f"unknown stream {name!r}")

    def _labels_stream_spec(self) -> HttpJsonStreamSpec:
        return self._LABELS_STREAM

    def _thread_detail_spec(self, thread_id: str) -> HttpJsonStreamSpec:
        return HttpJsonStreamSpec(
            name="thread_detail",
            method="GET",
            url=f"{_GMAIL_BASE}/threads/{quote(thread_id, safe='')}",
            record_path=(),
            primary_key="id",
            base_params={"format": "full"},
        )

    def _threads_stream_spec(
        self,
        *,
        max_records: int | None = None,
        query_override: str | None = None,
    ) -> HttpJsonStreamSpec:
        limits = [limit for limit in (self._max_threads, max_records) if limit is not None]
        return replace(
            self._THREADS_STREAM,
            base_params=self._thread_params(query_override=query_override),
            page_size=min([_THREAD_PAGE_SIZE, *limits]),
            max_records=min(limits) if limits else None,
        )

    def _thread_params(self, *, query_override: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {}
        query = self._query if query_override is None else query_override
        if query:
            params["q"] = query
        if self._label_ids:
            params["labelIds"] = list(self._label_ids)
        if self._include_spam_trash:
            params["includeSpamTrash"] = "true"
        return params

    def bind_runtime(self, *, session_factory, connector) -> None:
        from backend.core.connectors.oauth.account_tokens import credential_reader

        self._session_factory = session_factory
        self._runtime_connector = connector
        self.messages.bind(session_factory=session_factory, connector=connector)
        if connector.account_id is not None:
            self._account_credentials = credential_reader(
                session_factory, connector, self.credentials, self.config
            )

    def _resolve_access_token(self) -> str:
        if hasattr(self, "_account_credentials"):
            return self._account_credentials()["access_token"]
        if self._access_token:
            return self._access_token
        try:
            self._access_token = access_token_from_credentials(GMAIL_OAUTH, dict(self.credentials))
        except OAuthFlowError as exc:
            raise GmailAuthError(
                f"Gmail credentials unusable; reconnect the connector: {exc}"
            ) from exc
        return self._access_token

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._resolve_access_token()}"}

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        if isinstance(exc, GmailLabelsUnreadable):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=str(exc),
            )

        if isinstance(exc, (GmailAuthError, OAuthFlowError)):
            return ConnectorError.from_kind(
                ConnectorErrorKind.AUTH_REVOKED,
                message=str(exc),
            )

        if isinstance(exc, requests.HTTPError) and exc.response is not None:
            status_code = exc.response.status_code
            if status_code == 401:
                return ConnectorError.from_kind(
                    ConnectorErrorKind.AUTH_REVOKED,
                    message="Gmail rejected the OAuth token. Re-authorize the Gmail connector.",
                )
            if status_code == 400:
                payload = _google_error_payload(exc)
                return ConnectorError.from_kind(
                    ConnectorErrorKind.CONFIG_INVALID,
                    message=_google_error_message(
                        payload,
                        fallback="Gmail rejected the connector settings. Check the search query.",
                    ),
                )
            if _is_rate_limited_response(exc):
                return ConnectorError.from_kind(
                    ConnectorErrorKind.RATE_LIMITED,
                    message=(
                        "Gmail's per-user quota was exceeded. The next sync continues "
                        "where this one stopped."
                    ),
                )
            if status_code == 403:
                payload = _google_error_payload(exc)
                if _is_gmail_api_disabled(payload):
                    return ConnectorError.from_kind(
                        ConnectorErrorKind.CONFIG_INVALID,
                        message=_gmail_api_disabled_message(payload),
                    )
                if _is_insufficient_scope(payload):
                    return ConnectorError.from_kind(
                        ConnectorErrorKind.AUTH_REVOKED,
                        message=(
                            "Gmail OAuth token is missing gmail.readonly. Re-authorize the "
                            "connector after the Gmail scope is enabled on the OAuth "
                            "consent screen."
                        ),
                    )
                return ConnectorError.from_kind(
                    ConnectorErrorKind.PERMISSION_DRIFT,
                    message=_google_error_message(
                        payload,
                        fallback=(
                            "Gmail denied access. Check mailbox access and Google Workspace policy."
                        ),
                    ),
                )

        return HttpJsonSource.categorize_error(exc)


# Google enforces the per-user quota per minute, so the ladder has to outlast
# a full window (about 2 minutes in total) before the sync gives up.
_RATE_LIMIT_BACKOFF_SECONDS = (2, 4, 8, 16, 30, 60)


def _is_rate_limited_response(exc: requests.HTTPError) -> bool:
    response = exc.response
    if response is None:
        return False
    if response.status_code == 429:
        return True
    return response.status_code == 403 and is_google_rate_limited(_google_error_payload(exc))


__all__ = ["GmailAuthError", "GmailSource"]
