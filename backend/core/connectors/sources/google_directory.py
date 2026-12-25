"""Read the Workspace staff directory into a complete, versioned source table."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

from backend.core.connectors.providers.connection_access import (
    ConnectionUnavailable,
    open_connection,
)
from backend.core.connectors.providers.http import ProviderError, json_body, send
from backend.core.connectors.sources.base import Source, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.errors import ConnectorError, ConnectorErrorKind
from backend.core.connectors.sources.google_errors import is_google_rate_limited
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec, SetupGuide

API_BASE = "https://admin.googleapis.com/admin/directory/v1"
SOURCE_PATH = "google_directory:users"
TABLE_NAME = "Google Workspace users"
USER_FIELDS = (
    "id,primaryEmail,name,aliases,nonEditableAliases,suspended,archived,orgUnitPath,"
    "organizations,relations,externalIds,customerId"
)
CHECK_FIXES = {
    401: "Reconnect and sign in to Google again.",
    403: "Sign in with a Workspace administrator who can read staff accounts, and allow "
    "all directory permissions. If Google says the API is disabled or the app is blocked, "
    "ask your administrator to enable Admin SDK API and approve Lodge in API controls.",
}


class GoogleDirectoryError(ProviderError):
    """A directory read failed; incomplete snapshots must never be published."""

    def connector_error(self) -> ConnectorError:
        if self.status_code == 403 and is_google_rate_limited(self.response):
            return ConnectorError.from_kind(
                ConnectorErrorKind.RATE_LIMITED, message=str(self), retry_after=self.retry_after
            )
        return super().connector_error()


def describe_error(body: Any) -> str:
    error = body.get("error") if isinstance(body, dict) else None
    return str(error.get("message", "")) if isinstance(error, dict) else ""


def table_row(record: dict[str, Any]) -> dict[str, Any]:
    """Keep Google's complete response alongside plain columns for ontology mapping."""
    row = {"id": record["id"], "source_json": json.dumps(record, ensure_ascii=False)}
    name = record.get("name") or {}
    if not isinstance(name, dict) or any(
        key in record and not isinstance(record[key], bool) for key in ("suspended", "archived")
    ):
        raise GoogleDirectoryError("Google returned invalid staff names or account status.")
    row.update(
        email=record.get("primaryEmail"),
        full_name=name.get("fullName"),
        given_name=name.get("givenName"),
        family_name=name.get("familyName"),
        suspended=bool(record.get("suspended", False)),
        archived=bool(record.get("archived", False)),
        org_unit=record.get("orgUnitPath"),
    )
    return row


@SourceRegistry.register
class GoogleDirectorySource(Source):
    connector_type = "google_directory"
    OUTPUT_KINDS = ("tables",)
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self.rows: list[dict[str, Any]] = []
        self.complete = False
        self.cancel: Callable[[], bool] | None = None
        self.progress: Callable[[dict[str, Any]], None] | None = None
        self.session_factory: Any = None
        self.connector: Any = None

    def bind_runtime(self, *, session_factory: Any, connector: Any) -> None:
        self.session_factory, self.connector = session_factory, connector

    def set_cancel_checker(self, checker: Callable[[], bool] | None) -> None:
        self.cancel = checker

    def set_progress_reporter(self, reporter: Callable[[dict[str, Any]], None] | None) -> None:
        self.progress = reporter

    def check_cancelled(self) -> None:
        if self.cancel is not None and self.cancel():
            raise GoogleDirectoryError("Google Workspace directory sync cancelled.")

    def access_token(self) -> str:
        self.check_cancelled()
        if self.connector is None:
            raise GoogleDirectoryError("Google Workspace directory runtime is unavailable.")
        try:
            grant = open_connection(
                self.session_factory,
                connector_id=self.connector.id,
                project_id=self.connector.project_id,
                tenant_id=self.connector.tenant_id,
                connector_type=self.connector_type,
                actor_id=self.credentials.get("__lodge_actor_id"),
                background=bool(self.credentials.get("__lodge_background")),
                action="read",
            )
        except ConnectionUnavailable as exc:
            raise GoogleDirectoryError(str(exc)) from exc
        token = grant.credentials.get("access_token")
        if not isinstance(token, str) or not token:
            raise GoogleDirectoryError("Reconnect Google Workspace directory: sign-in is missing.")
        return token

    def request(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        token = self.access_token()
        response = send(
            "GET",
            f"{API_BASE}/{path}",
            error_type=GoogleDirectoryError,
            provider="Google Workspace directory",
            describe=describe_error,
            request_id_header=None,
            headers={"Authorization": f"Bearer {token}"},
            params=params,
        )
        data = json_body(response, GoogleDirectoryError, "Google Workspace directory")
        if not isinstance(data, dict):
            raise GoogleDirectoryError("Google returned an invalid directory response.")
        return data

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            self.request(
                "users", {"customer": "my_customer", "maxResults": 1, "fields": "users(id)"}
            )
        except ProviderError as exc:
            return False, exc.explained(CHECK_FIXES)
        return True, None

    async def pages(self, path: str, key: str, **params: Any):
        seen: set[str] = set()
        while True:
            data = await asyncio.to_thread(self.request, path, params)
            records = data.get(key, [])
            if not isinstance(records, list) or any(
                not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]
                for row in records
            ):
                raise GoogleDirectoryError("Google returned invalid directory records.")
            yield records
            if "nextPageToken" not in data:
                return
            token = data["nextPageToken"]
            if not isinstance(token, str) or not token or token in seen:
                raise GoogleDirectoryError(
                    "Google returned invalid or repeated directory pagination."
                )
            seen.add(token)
            params["pageToken"] = token

    async def preview_sync(self, *, session_factory, connector, streams) -> dict:
        data = await asyncio.to_thread(
            self.request,
            "users",
            {
                "customer": "my_customer",
                "maxResults": 5,
                "projection": "full",
                "fields": f"users({USER_FIELDS})",
            },
        )
        rows = data.get("users", [])
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]
            for row in rows
        ):
            raise GoogleDirectoryError("Google returned invalid directory records.")
        return {
            "status": "record_preview",
            "connector_type": self.connector_type,
            "stream_name": "users",
            "query": {"sample_limit": 5},
            "records": [
                {
                    "id": row["id"],
                    "title": row.get("primaryEmail") or row["id"],
                    "stream_name": "users",
                    "data": row,
                }
                for row in rows
            ],
            "totals": {
                "sample_records": len(rows),
                "records_found": len(rows),
                "records_to_process": len(rows),
                "records_to_skip": 0,
            },
            "warnings": ["Preview shows up to five complete staff records. Sync reads all staff."],
        }

    def materialized_source_path(self, stream: Stream) -> str:
        return SOURCE_PATH

    def streams(self) -> list[Stream]:
        return [DirectoryStream(self)]

    def finalize_sync(self, *, session_factory, connector, processed_document_ids) -> dict:
        if not self.complete:
            raise GoogleDirectoryError(
                "Directory read is incomplete; existing tables were preserved."
            )
        if self.connector is None or any(
            getattr(connector, key, None) != getattr(self.connector, key)
            for key in ("id", "project_id", "tenant_id")
        ):
            raise GoogleDirectoryError("Directory runtime does not match this connection.")
        from backend.core.connectors.sources.google_directory_table import commit_staff

        self.check_cancelled()
        table = commit_staff(self, session_factory, connector)
        return {self.connector_type: {"tables": [table]}}

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        if isinstance(exc, ProviderError):
            return exc.connector_error()
        return Source.categorize_error(exc)

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> list[str]:
        return [TABLE_NAME]

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Google Workspace directory",
            documentation_url="https://developers.google.com/workspace/admin/directory/v1/guides",
            supports_oauth=True,
            oauth_provider_key=cls.connector_type,
            config_schema={"type": "object", "properties": {}},
            features={
                "supports_incremental": False,
                "trigger_modes": ["scheduled", "manual"],
                "default_sync_interval_minutes": 60,
                "minimum_sync_interval_minutes": 5,
            },
            setup_guide=SetupGuide(
                console_url="https://admin.google.com/",
                console_label="Open Google Admin",
                steps=[
                    "Use a Google Workspace administrator who can read staff accounts. "
                    "A personal Gmail account cannot read a Workspace directory.",
                    "Select Sign in with Google and allow the read-only directory permissions. "
                    "If your organization blocks Lodge, ask your Workspace administrator to "
                    "approve it under Security > Access and data control > API controls.",
                    "Choose the intended project under connection access, "
                    "and allow unattended pipeline use for scheduled refreshes.",
                    "Connect. Staff appears in the Google Workspace users table. Use ontology "
                    "mappings to link staff by Google ID or email. Importing staff does not invite "
                    "them or grant Lodge roles.",
                ],
            ),
        )


class DirectoryStream(Stream):
    name = "users"
    primary_key = "id"
    state_mode = "internal"
    emit_documents = False

    def __init__(self, source: GoogleDirectorySource) -> None:
        self.source = source

    async def read_records(self, sync_mode: SyncMode, stream_state: dict | None = None):
        source = self.source
        source.rows = []
        source.complete = False
        async for page in source.pages(
            "users",
            "users",
            customer="my_customer",
            maxResults=500,
            projection="full",
            fields=f"nextPageToken,users({USER_FIELDS})",
        ):
            for record in page:
                source.check_cancelled()
                source.rows.append(table_row(record))
                yield StreamRecord(data={"id": record["id"]})
            if source.progress:
                source.progress(
                    {
                        "phase": "reading_staff",
                        "message": f"Read {len(source.rows)} staff accounts",
                    }
                )
        source.check_cancelled()
        source.complete = True
