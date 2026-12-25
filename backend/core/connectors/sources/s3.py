"""S3 ``Source`` — native, parallel to GoogleDriveSource and OneDriveSource.

Wraps ``S3StorageProvider`` in the ``Source`` / ``Stream`` contract so
the worker's external-state ingestion loop treats S3 the same as
the other file sources. One source yields one ``files`` stream;
records are deduped against the Documents table via the S3 key
(``FileInfo.path``).

Auth is static API keys, not OAuth. S3 stays native because it is
file-shaped: the worker needs ``provider.read_file(path)`` to
download bytes for category handlers, which a row-streaming helper
doesn't expose.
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
    truncate_error_message,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import (
    FILE_INGEST_CATEGORY_SCHEMA,
    FILE_INGEST_OVERRIDES_SCHEMA,
    ConfigSpec,
)


class S3FilesStream(Stream):
    """Single stream for an S3 connector — yields every object."""

    name = "files"
    primary_key = "path"
    cursor_field = None
    state_mode = "external"

    def __init__(self, provider: Any) -> None:
        # ``provider`` is an ``S3StorageProvider``; typed Any so
        # boto3 isn't pulled in at class definition time on the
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
class S3Source(Source):
    """S3 connector source.

    Reads from a single bucket, optionally scoped to a key prefix.
    Multi-bucket and cross-account access are out of scope — operators
    needing those should configure multiple connectors.
    """

    connector_type = "s3"
    OUTPUT_KINDS = ("documents", "tables")
    SCOPE_FIELDS = ["bucket", "prefix"]

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        # Deferred import so the scheduler doesn't pay boto3's
        # module-load cost on workers that don't run S3 syncs.
        from backend.core.storage.s3 import S3StorageProvider

        self._provider = S3StorageProvider(
            credentials=credentials,
            bucket=config.get("bucket", ""),
            region=config.get("region", ""),
            prefix=config.get("prefix"),
        )

    @property
    def provider(self) -> Any:
        """Underlying storage provider — used by file-category handlers
        to download bytes via ``provider.read_file(path)``."""
        return self._provider

    def check_connection(self) -> tuple[bool, Optional[str]]:
        """Verify the IAM credentials can reach the configured bucket.

        Issues a single ``head_bucket`` call (the cheapest auth-and-
        existence probe S3 offers — no list of keys, no body
        download). Runs synchronously against a fresh boto3 client
        so the admin "Test connection" path doesn't need an event
        loop. Any boto3/botocore exception is routed through
        ``categorize_error`` to produce an operator-readable reason.
        """
        try:
            client = self._provider.build_client_sync()
            client.head_bucket(Bucket=self.config.get("bucket", ""))
            return True, None
        except Exception as exc:  # noqa: BLE001 — Source contract: never raise
            err = self.categorize_error(exc)
            return False, err.message

    def streams(self) -> list[Stream]:
        return [S3FilesStream(self._provider)]

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Amazon S3",
            documentation_url="https://docs.aws.amazon.com/AmazonS3/latest/userguide/Welcome.html",
            supports_oauth=False,
            config_schema={
                "type": "object",
                "required": ["bucket", "region"],
                "properties": {
                    "allow_object_writes": {
                        "type": "boolean",
                        "default": False,
                        "title": "Allow reviewed object writes",
                    },
                    "display_name": {
                        "type": "string",
                        "title": "Display name",
                        "description": "Friendly name shown in the connector list.",
                    },
                    "bucket": {
                        "type": "string",
                        "title": "Bucket name",
                        "description": (
                            "S3 bucket to ingest from. The IAM credentials below "
                            "must have s3:ListBucket and s3:GetObject on this bucket."
                        ),
                    },
                    "region": {
                        "type": "string",
                        "title": "Region",
                        "description": (
                            "AWS region the bucket lives in (e.g. us-east-1, eu-west-1)."
                        ),
                    },
                    "prefix": {
                        "type": "string",
                        "title": "Key prefix",
                        "description": (
                            "Optional. Restrict ingestion to keys under this prefix "
                            "(e.g. ``research/2024/``). Leave blank to ingest the entire bucket."
                        ),
                    },
                    "ingest": {
                        **FILE_INGEST_CATEGORY_SCHEMA,
                        "description": (
                            "Same per-category map as Google Drive and OneDrive. "
                            "Modes: off, extract, tables, register original file."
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
                "required": ["access_key_id", "secret_access_key"],
                "properties": {
                    "access_key_id": {
                        "type": "string",
                        "title": "AWS access key ID",
                        "description": (
                            "IAM access key with s3:ListBucket and s3:GetObject "
                            "permissions on the configured bucket. Use a dedicated "
                            "key with PutObject only when object writes are enabled."
                        ),
                    },
                    "secret_access_key": {
                        "type": "string",
                        "format": "password",
                        "title": "AWS secret access key",
                        "description": "Paired secret for the access key above.",
                        "x-lodge-secret": True,
                    },
                },
            },
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        """Map boto3 / botocore errors to the unified taxonomy.

        Three exception families on top of the cross-source baseline
        (``classify_common_errors`` handles Fernet + connection-family):
        - ``S3ConfigError`` from our provider — invalid credentials
          shape or missing bucket/region. Always terminal.
        - ``botocore.exceptions.ClientError`` — AWS API errors.
          ``Error.Code`` drives the kind: AccessDenied, NoSuchBucket,
          InvalidAccessKeyId, SignatureDoesNotMatch.
        - ``botocore.exceptions.NoCredentialsError`` /
          ``PartialCredentialsError`` — credentials missing entirely
          or only one half present.
        """
        # Lazy imports so non-S3 callers don't pay boto3/botocore
        # at scheduler boot.
        try:
            from botocore.exceptions import (
                ClientError,
                NoCredentialsError,
                PartialCredentialsError,
            )
        except ImportError:  # pragma: no cover — boto3 always present in prod
            ClientError = NoCredentialsError = PartialCredentialsError = None  # type: ignore[assignment,misc]
        from backend.core.storage.s3 import S3ConfigError

        common = classify_common_errors(exc)
        if common is not None:
            return common

        message = truncate_error_message(exc)

        if isinstance(exc, S3ConfigError):
            return ConnectorError.from_kind(ConnectorErrorKind.CONFIG_INVALID, message=message)
        if NoCredentialsError is not None and isinstance(
            exc, (NoCredentialsError, PartialCredentialsError)
        ):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CREDENTIALS_CORRUPTED, message=message
            )
        if ClientError is not None and isinstance(exc, ClientError):
            code = (
                exc.response.get("Error", {}).get("Code", "")
                if hasattr(exc, "response") and isinstance(exc.response, dict)
                else ""
            )
            if code in ("InvalidAccessKeyId", "SignatureDoesNotMatch"):
                return ConnectorError.from_kind(ConnectorErrorKind.AUTH_REVOKED, message=message)
            if code == "AccessDenied":
                return ConnectorError.from_kind(
                    ConnectorErrorKind.PERMISSION_DRIFT, message=message
                )
            if code in ("NoSuchBucket", "NoSuchKey"):
                return ConnectorError.from_kind(
                    ConnectorErrorKind.FOLDER_NOT_FOUND, message=message
                )
            if code in ("SlowDown", "ThrottlingException"):
                return ConnectorError.from_kind(ConnectorErrorKind.RATE_LIMITED, message=message)
            # Fall through to UNKNOWN for unmapped AWS error codes;
            # the worker promotes after the 5-failure threshold.

        return ConnectorError.from_kind(ConnectorErrorKind.UNKNOWN, message=message)


__all__ = ["S3Source", "S3FilesStream"]
