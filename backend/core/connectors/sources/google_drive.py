"""Google Drive `Source` adapter.

Thin wrapper around the existing `GoogleDriveStorageProvider`. The
worker's dedup + handler dispatch loop sees `FileInfo` objects
unchanged from before; they flow through a `GoogleDriveSource` →
`GoogleDriveFilesStream` → `StreamRecord(file_info=...)` chain
instead of being returned directly from `provider.list_files()`.

`categorize_error` and `spec` live here rather than in a centralized
helper because they're SDK-specific — Drive's exception types and
admin form fields are Drive's concern, not the abstract layer's.
"""

from __future__ import annotations

from typing import Any, AsyncIterator, Callable, Optional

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
    parse_retry_after,
    truncate_error_message,
)
from backend.core.connectors.sources.google_errors import (
    http_error_payload,
    is_google_rate_limited,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import (
    FILE_INGEST_CATEGORY_SCHEMA,
    FILE_INGEST_OVERRIDES_SCHEMA,
    ConfigSpec,
)


class GoogleDriveFilesStream(Stream):
    """Single stream for a Google Drive connector — yields every file.

    `state_mode="external"` means the worker looks this stream up in
    the Documents table by `source_path` to decide which files actually
    need processing. The stream itself always iterates every file from
    `GoogleDriveStorageProvider.iter_files()` — the orphan-file bug we
    fixed in #76 proved that any incremental query on the provider side
    is dangerous, so the full provider listing + Documents-table dedup
    pattern is the canonical file-source flow.
    """

    name = "files"
    primary_key = "path"
    cursor_field = None
    state_mode = "external"

    def __init__(self, provider: Any) -> None:
        # `provider` is a `GoogleDriveStorageProvider`, typed as Any
        # to avoid importing the heavy googleapiclient module at class
        # definition time (Risk R1 in the roadmap). The actual type is
        # checked at runtime only when `read_records` runs.
        self._provider = provider
        self._should_cancel: Optional[Callable[[], bool]] = None

    def set_should_cancel(self, should_cancel: Optional[Callable[[], bool]]) -> None:
        self._should_cancel = should_cancel

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        # Drive is always full-refresh at the provider level; the
        # worker's dedup loop turns that into incremental behavior via
        # the Documents-table lookup. `stream_state` is deliberately
        # ignored here.
        del sync_mode, stream_state
        iter_files = getattr(self._provider, "iter_files", None)
        if callable(iter_files):
            try:
                file_iterator = iter_files(should_cancel=self._should_cancel)
            except TypeError:
                file_iterator = iter_files()
            async for fi in file_iterator:
                yield StreamRecord(
                    data=fi.model_dump(),
                    file_info=fi,
                )
            return

        files = await self._provider.list_files()
        for fi in files:
            yield StreamRecord(
                data=fi.model_dump(),
                file_info=fi,
            )


def _id_list(config: dict[str, Any], key: str) -> list[str]:
    from backend.core.connectors.security.resource_ids import FOLDER_ID_RE

    value = config.get(key) or []
    if not isinstance(value, list) or not all(
        isinstance(item, str) and FOLDER_ID_RE.fullmatch(item) for item in value
    ):
        raise ValueError(f"{key} must be a list of Google Drive IDs")
    return value


def _override_only_file_ids(config: dict[str, Any]) -> list[str]:
    """The files a connection can ingest when per-file overrides are all that turn any on.

    A connection set up for one or a few sheets keeps every kind of file off and
    turns those sheets on by id. Listing the whole Drive to find them read every
    file the login can see on every sync, which spent the person's Google quota
    and failed the sync with "User rate limit exceeded". Reading just those files
    finds the same ones. Anything else, such as a folder override or a kind left
    on, can reach files the overrides do not name, so the whole listing stays.
    """
    from backend.core.connectors.security.resource_ids import FOLDER_ID_RE
    from backend.core.ingestion.categories import override_only_sources

    file_ids = override_only_sources(config)
    if not all(FOLDER_ID_RE.fullmatch(source) for source in file_ids):
        return []
    return file_ids


def _picks_items(config: dict[str, Any]) -> bool:
    """Whether the connection names a folder, shared drive, or files to read."""
    return bool(
        config.get("folder_id")
        or config.get("drive_id")
        or config.get("folder_ids")
        or config.get("file_ids")
    )


def reads_only_file_ids(config: dict[str, Any]) -> list[str]:
    """The only files a sync of this connection reads, when that is how it is narrowed.

    Empty when the connection names its folders or files, or reads everything
    the login can see. This is the rule the sync itself applies, so pages that
    say what a connection reads use it instead of working it out again.
    """
    if _picks_items(config):
        return []
    return _override_only_file_ids(config)


@SourceRegistry.register
class GoogleDriveSource(Source):
    """Google Drive connector source.

    Delegates all I/O to the existing `GoogleDriveStorageProvider` so
    the OAuth flow, credential refresh, folder scoping, and file
    listing logic are unchanged. The only added behavior is
    wrapping the provider in a `Stream` interface the worker can
    consume polymorphically.
    """

    connector_type = "google_drive"
    OUTPUT_KINDS = ("documents", "tables")

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        # Deferred import: pulling in googleapiclient at module load
        # slows every worker startup, even ones that don't touch Drive.
        # The import runs once per source instantiation.
        from backend.core.connectors.providers.google_drive import GoogleDriveStorageProvider

        folder_ids = _id_list(config, "folder_ids")
        file_ids = _id_list(config, "file_ids")
        if not _picks_items(config):
            file_ids = _override_only_file_ids(config)
        self._provider = GoogleDriveStorageProvider(
            credentials=credentials,
            folder_id=config.get("folder_id"),
            drive_id=config.get("drive_id"),
            folder_ids=folder_ids,
            file_ids=file_ids,
            skipped_items=self.skipped_items,
            chosen_names=self.chosen_names,
        )

    def bind_runtime(self, *, session_factory: Callable[[], Any], connector: Any) -> None:
        """Let the provider name a chosen item Google refuses by its saved name."""
        from backend.core.connectors.runtime.configured_items import saved_item_names

        def lookup(items: list[str]) -> dict[str, str]:
            with session_factory() as session:
                return saved_item_names(session, connector, items)

        self._provider.set_saved_names(lookup)

    @property
    def provider(self) -> Any:
        """Expose the underlying storage provider.

        File-category handlers (`DocumentTextHandler`,
        `StructuredTableHandler`, `MediaRegisterHandler`) call
        `provider.read_file(path)` to download bytes, so the worker
        passes this through to them. Once the internal-state path
        lands, database / API sources will not expose this
        attribute — their records don't need a separate byte-fetch
        step because the data is already in `record.data`.
        """
        return self._provider

    def check_connection(self) -> tuple[bool, Optional[str]]:
        # This synchronous connector cannot safely perform network I/O
        # from the async admin health path.
        raise NotImplementedError("check_connection is not yet implemented")

    def streams(self) -> list[Stream]:
        return [GoogleDriveFilesStream(self._provider)]

    @classmethod
    def spec(cls) -> ConfigSpec:
        """Drive's admin form schema.

        Currently rendered by a hand-coded folder picker rather than
        the generic schema form (the picker calls the Drive Picker API
        to walk the user's drives interactively, which the schema form
        can't do). The picker stays a Drive specialization
        and this spec is used primarily for the type listing in
        `/api/connectors/types`.
        """
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Google Drive",
            documentation_url="https://developers.google.com/workspace/drive/api/guides/about-sdk",
            supports_oauth=True,
            oauth_provider_key="google_drive",
            config_schema={
                "type": "object",
                # `folder_id` is intentionally optional: the in-app
                # folder picker writes `{}` (entire My Drive) or
                # `{drive_id: ...}` (shared drive root) as valid scopes.
                # The previous `required: ["folder_id"]` lied about
                # actual behavior and would block PATCH validation for
                # the My Drive / shared-drive-root cases.
                "properties": {
                    "display_name": {
                        "type": "string",
                        "title": "Display name",
                        "description": "Friendly name shown in the connector list.",
                    },
                    "folder_id": {
                        "type": "string",
                        "title": "Folder ID",
                        "description": (
                            "Drive folder to ingest. Picked via the in-app folder "
                            "selector — operators rarely set this by hand. "
                            "Leave blank to sync My Drive (or the shared drive root)."
                        ),
                    },
                    "folder_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "title": "Folders",
                        "description": (
                            "Folders to sync, each with everything inside. When folders or "
                            "files are chosen, nothing else in the drive is read."
                        ),
                    },
                    "file_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "title": "Files",
                        "description": "Single files to sync on their own.",
                    },
                    "drive_id": {
                        "type": "string",
                        "title": "Shared drive ID",
                        "description": (
                            "Optional. Set when ingesting from a shared drive instead of My Drive."
                        ),
                    },
                    "ingest": {
                        **FILE_INGEST_CATEGORY_SCHEMA,
                        "description": (
                            "Controls which file categories are ingested and how. "
                            "Allowed modes: off, extract (documents), tables "
                            "(spreadsheets), register original file."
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
        """Map Google API client + auth library exceptions to the unified taxonomy.

        Static so callers (notably `_wrap_drive_call` in
        `backend/api/connectors/drive.py`) can classify errors without
        instantiating a full `GoogleDriveSource` — the method has no
        instance state to read.
        """
        # Lazy imports — keeps the scheduler boot path from pulling
        # in the heavyweight Google libs at module load time.
        try:
            from googleapiclient.errors import HttpError
        except ImportError:  # pragma: no cover - googleapiclient always present
            HttpError = None  # type: ignore[assignment,misc]

        try:
            from google.auth.exceptions import RefreshError
        except ImportError:  # pragma: no cover - google-auth always present
            RefreshError = None  # type: ignore[assignment,misc]

        common = classify_common_errors(exc)
        if common is not None:
            return common

        message = truncate_error_message(exc)

        # RefreshError fires when google-auth can't get a new access
        # token from the stored refresh token (revoked, expired,
        # scope changed). Always terminal — the user has to re-authorize.
        if RefreshError is not None and isinstance(exc, RefreshError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.AUTH_REVOKED,
                message=message,
            )
        if HttpError is not None and isinstance(exc, HttpError):
            status_code = getattr(getattr(exc, "resp", None), "status", None)
            if status_code == 401:
                return ConnectorError.from_kind(
                    ConnectorErrorKind.AUTH_REVOKED,
                    message=message,
                )
            if status_code == 403 and is_google_rate_limited(http_error_payload(exc)):
                resp_headers = getattr(getattr(exc, "resp", None), "headers", None)
                return ConnectorError.from_kind(
                    ConnectorErrorKind.RATE_LIMITED,
                    message=message,
                    retry_after=parse_retry_after(resp_headers),
                )
            if status_code == 403:
                return ConnectorError.from_kind(
                    ConnectorErrorKind.PERMISSION_DRIFT,
                    message=message,
                )
            if status_code == 404:
                return ConnectorError.from_kind(
                    ConnectorErrorKind.FOLDER_NOT_FOUND,
                    message=message,
                )
            if status_code == 429:
                # `resp.headers` is a dict on googleapiclient HttpError;
                # the shared parser handles both dict and httpx.Headers.
                resp_headers = getattr(getattr(exc, "resp", None), "headers", None)
                return ConnectorError.from_kind(
                    ConnectorErrorKind.RATE_LIMITED,
                    message=message,
                    retry_after=parse_retry_after(resp_headers),
                )
            if isinstance(status_code, int) and 500 <= status_code < 600:
                return ConnectorError.from_kind(
                    ConnectorErrorKind.UPSTREAM_5XX,
                    message=message,
                )

        return ConnectorError.from_kind(ConnectorErrorKind.UNKNOWN, message=message)
