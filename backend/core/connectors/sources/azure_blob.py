"""Azure Blob source with identity-first authentication and paged listing."""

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
    truncate_error_message,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import (
    DOCUMENT_EXTRACTION_SCHEMA,
    FILE_INGEST_CATEGORY_SCHEMA,
    FILE_INGEST_OVERRIDES_SCHEMA,
    ConfigSpec,
)


class AzureBlobFilesStream(Stream):
    name = "files"
    primary_key = "path"
    cursor_field = None
    state_mode = "external"

    def __init__(self, provider: Any) -> None:
        self._provider = provider

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        async for file_info in self._provider.iter_files():
            yield StreamRecord(data=file_info.model_dump(), file_info=file_info)


@SourceRegistry.register
class AzureBlobSource(Source):
    connector_type = "azure_blob"
    OUTPUT_KINDS = ("documents", "tables")
    SCOPE_FIELDS = ["account_url", "container", "prefix"]

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        from backend.core.storage.azure_blob import AzureBlobStorageProvider

        self._provider = AzureBlobStorageProvider(
            credentials=credentials,
            account_url=str(config.get("account_url") or "").strip(),
            container=str(config.get("container") or "").strip(),
            prefix=config.get("prefix"),
        )

    @property
    def provider(self) -> Any:
        return self._provider

    def check_connection(self) -> tuple[bool, Optional[str]]:
        try:
            self._provider.build_container_client_sync().get_container_properties()
            return True, None
        except Exception as exc:  # noqa: BLE001 - Source contract never raises
            error = self.categorize_error(exc)
            return False, error.message

    def streams(self) -> list[Stream]:
        return [AzureBlobFilesStream(self._provider)]

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Azure Blob Storage",
            documentation_url="https://learn.microsoft.com/azure/storage/blobs/",
            supports_oauth=False,
            config_schema={
                "type": "object",
                "required": ["account_url", "container"],
                "properties": {
                    "allow_object_writes": {
                        "type": "boolean",
                        "default": False,
                        "title": "Allow reviewed object writes",
                    },
                    "display_name": {
                        "type": "string",
                        "title": "Display name",
                    },
                    "account_url": {
                        "type": "string",
                        "title": "Storage account URL",
                        "description": "For example https://myaccount.blob.core.windows.net.",
                    },
                    "container": {
                        "type": "string",
                        "title": "Container",
                        "description": "Container Lodge may list and read.",
                    },
                    "prefix": {
                        "type": "string",
                        "title": "Blob prefix",
                        "description": "Optional path prefix such as imports/archive/.",
                    },
                    "ingest": FILE_INGEST_CATEGORY_SCHEMA,
                    "document_extraction": DOCUMENT_EXTRACTION_SCHEMA,
                    "ingest_overrides": FILE_INGEST_OVERRIDES_SCHEMA,
                },
            },
            credentials_schema={
                "type": "object",
                "properties": {
                    "connection_string": {
                        "type": "string",
                        "format": "password",
                        "title": "Connection string",
                        "description": (
                            "Optional. Leave blank to use az login locally or managed identity "
                            "in deployment."
                        ),
                        "x-lodge-secret": True,
                    },
                    "sas_token": {
                        "type": "string",
                        "format": "password",
                        "title": "SAS token",
                        "description": "Optional read/list SAS token.",
                        "x-lodge-secret": True,
                    },
                },
            },
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        from backend.core.storage.azure_blob import AzureBlobConfigError

        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, AzureBlobConfigError):
            message = truncate_error_message(exc)
            return ConnectorError.from_kind(ConnectorErrorKind.CONFIG_INVALID, message=message)
        try:
            from azure.core.exceptions import ClientAuthenticationError, HttpResponseError
        except ImportError:  # pragma: no cover - dependency is installed in production
            ClientAuthenticationError = HttpResponseError = None  # type: ignore[assignment,misc]
        if ClientAuthenticationError is not None and isinstance(exc, ClientAuthenticationError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.AUTH_REVOKED,
                message="Azure identity authentication failed.",
            )
        if HttpResponseError is not None and isinstance(exc, HttpResponseError):
            status = getattr(exc, "status_code", None)
            if status in {401}:
                kind = ConnectorErrorKind.AUTH_REVOKED
            elif status in {403}:
                kind = ConnectorErrorKind.PERMISSION_DRIFT
            elif status in {404}:
                kind = ConnectorErrorKind.FOLDER_NOT_FOUND
            elif status in {408, 429}:
                kind = ConnectorErrorKind.RATE_LIMITED
            elif status is not None and status >= 500:
                kind = ConnectorErrorKind.UPSTREAM_5XX
            else:
                kind = ConnectorErrorKind.UNKNOWN
            code = str(getattr(exc, "error_code", "") or "Azure request failed")
            return ConnectorError.from_kind(kind, message=f"{code} (HTTP {status or 'unknown'})")
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )


__all__ = ["AzureBlobFilesStream", "AzureBlobSource"]
