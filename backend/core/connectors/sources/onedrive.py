"""OneDrive `Source` — parallel to GoogleDriveSource.

Wraps `OneDriveStorageProvider` in the `Source` / `Stream` contract
so the worker can iterate OneDrive files
polymorphically. The source exposes a single external-state stream
(`files`) just like Drive, so no changes to the worker's dedup
loop are required — the Documents-table dedup already handles
per-file incremental behavior via `source_path` (Graph item id).
"""

from __future__ import annotations

from typing import Any, AsyncIterator, Optional

from backend.core.connectors.sources.base import (
    ConnectorError,
    Source,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.errors import (
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import (
    FILE_INGEST_CATEGORY_SCHEMA,
    FILE_INGEST_OVERRIDES_SCHEMA,
    ConfigSpec,
)


class OneDriveFilesStream(Stream):
    """Single stream for a OneDrive connector — yields every file."""

    name = "files"
    primary_key = "path"
    cursor_field = None
    state_mode = "external"

    def __init__(self, provider: Any) -> None:
        # `provider` is a `OneDriveStorageProvider`, typed as Any to
        # avoid importing httpx/Graph at class definition time on the
        # scheduler's startup path.
        self._provider = provider

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        files = await self._provider.list_files()
        for fi in files:
            yield StreamRecord(data=fi.model_dump(), file_info=fi)


@SourceRegistry.register
class OneDriveSource(Source):
    """OneDrive connector source.

    Delegates all I/O to `OneDriveStorageProvider`. Multi-stream
    (shared drive enumeration, tenant-wide search, etc.) is not
    supported here — one source yields one stream.
    """

    connector_type = "onedrive"
    SCOPE_FIELDS = ["drive_id", "folder_id"]
    OUTPUT_KINDS = ("documents", "tables")

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        # Deferred import: pulling in httpx.AsyncClient at module
        # load slows scheduler startup even for workers that don't
        # touch OneDrive.
        from backend.core.connectors.providers.onedrive import OneDriveStorageProvider

        self._provider = OneDriveStorageProvider(
            credentials=credentials,
            folder_id=config.get("folder_id"),
            drive_id=config.get("drive_id"),
        )

    def bind_runtime(self, *, session_factory, connector) -> None:
        from backend.core.connectors.oauth.account_tokens import credential_reader

        if connector.account_id is not None:
            self._provider.account_credentials = credential_reader(
                session_factory, connector, self.credentials, self.config
            )

    @property
    def provider(self) -> Any:
        """Underlying storage provider — used by file-category handlers
        to download bytes via `provider.read_file(path)`."""
        return self._provider

    def check_connection(self) -> tuple[bool, Optional[str]]:
        # This synchronous connector cannot safely perform network I/O
        # from the async admin health path.
        raise NotImplementedError("check_connection is not yet implemented")

    def streams(self) -> list[Stream]:
        return [OneDriveFilesStream(self._provider)]

    @classmethod
    def spec(cls) -> ConfigSpec:
        """OneDrive's admin form schema.

        OneDrive uses the same per-category ingest map as Drive, plus
        an optional `drive_id` (for shared drives) and `folder_id`
        (Graph item id). The schema-driven form generator renders these
        directly — there's no special folder picker, the operator
        pastes the item id from the OneDrive URL.
        """
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="OneDrive",
            documentation_url="https://learn.microsoft.com/graph/onedrive-concept-overview",
            supports_oauth=True,
            oauth_provider_key="onedrive",
            config_schema={
                "type": "object",
                "properties": {
                    "display_name": {
                        "type": "string",
                        "title": "Display name",
                        "description": "Friendly name shown in the connector list.",
                    },
                    "drive_id": {
                        "type": "string",
                        "title": "Drive ID",
                        "description": (
                            "Optional. Set when ingesting from a shared drive instead of /me/drive."
                        ),
                    },
                    "folder_id": {
                        "type": "string",
                        "title": "Folder item ID",
                        "description": (
                            "Optional. Graph item id of the folder to scope ingestion. "
                            "Leave blank to walk the entire drive from root."
                        ),
                    },
                    "ingest": {
                        **FILE_INGEST_CATEGORY_SCHEMA,
                        "description": (
                            "Same per-category map as Google Drive. Modes: off, "
                            "extract, tables, register original file."
                        ),
                    },
                    "ingest_overrides": {
                        **FILE_INGEST_OVERRIDES_SCHEMA,
                        "description": (
                            "Optional folder-path and source-id overrides. "
                            "Folder overrides cascade to descendants; source overrides win."
                        ),
                    },
                },
            },
            credentials_schema={
                "type": "object",
                "properties": {},
            },
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        """Map OneDrive / Microsoft Graph errors to the unified taxonomy.

        Three exception families on top of the cross-source baseline
        (`classify_common_errors` handles Fernet + connection-family):
        - `OneDriveAuthError` from `onedrive.py` — wraps an OAuth
          refresh failure. Always terminal (re-authorize required).
        - `httpx.HTTPStatusError` — Graph API HTTP failures. Status
          code drives the kind.
        - `httpx.RequestError` — connection / timeout / DNS issues
          httpx surfaces as its own subclasses (not OSError).
        """
        # Lazy imports — avoids forcing httpx at scheduler boot.
        try:
            import httpx
        except ImportError:  # pragma: no cover - httpx is always present
            httpx = None  # type: ignore[assignment,misc]
        from backend.core.connectors.oauth.flow import OAuthFlowError
        from backend.core.connectors.providers.onedrive import OneDriveAuthError

        common = classify_common_errors(exc)
        if common is not None:
            return common

        message = truncate_error_message(exc)

        if isinstance(exc, (OneDriveAuthError, OAuthFlowError)):
            return ConnectorError.from_kind(
                ConnectorErrorKind.AUTH_REVOKED,
                message=message,
            )
        if httpx is not None and isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(
                exc,
                status_401=ConnectorErrorKind.AUTH_REVOKED,
                status_403=ConnectorErrorKind.PERMISSION_DRIFT,
                status_404=ConnectorErrorKind.FOLDER_NOT_FOUND,
            )
        if httpx is not None and isinstance(exc, httpx.RequestError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=message,
            )

        return ConnectorError.from_kind(ConnectorErrorKind.UNKNOWN, message=message)
