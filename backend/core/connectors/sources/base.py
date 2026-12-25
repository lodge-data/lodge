"""Source and Stream abstractions for connector pluggability.

The goal is to make adding a new connector type (e.g. OneDrive, Postgres,
SharePoint) a matter of subclassing `Source` and registering it with the
`SourceRegistry`, without touching the ingestion worker or the handler
registry. Each `Source` represents a configured connector instance and
exposes one or more `Stream`s — a logical feed of records. For
file-storage sources a stream wraps `StorageProvider.iter_files()` (or
the list-based fallback) and emits one record per file. For database /
API sources a stream yields one record per row / API object.

Conventions inspired by Airbyte's Python CDK (reference only — we do
NOT depend on `airbyte_cdk`):

- `Source.streams()` returns a list of `Stream` instances
- `Stream.read_records(sync_mode, stream_state)` is an async generator
  that yields `StreamRecord`s
- State semantics are split by `Stream.state_mode`:
  - "external": dedup against existing persistent state (e.g. the
    Documents table for file sources). This is the default, and it is
    how Google Drive operates today — the Documents table acts as the
    file-level history dict.
  - "internal": the framework persists per-stream cursor state in the
    `connector_stream_states` table. This is what Postgres and future
    API sources will use. The internal path is not yet implemented;
    it is stubbed in the worker with a clear NotImplementedError.

For file streams, `StreamRecord.file_info` carries the original
`FileInfo` object through to the worker. This is a deliberate escape
hatch: the existing worker dedup + handler dispatch loop reads
`file_info.path`, `file_info.mime_type`, etc. directly, and rewriting
those consumers to read from `record.data` would mean touching the
handlers, which is out of scope for the connector refactor. File
streams set both `data` (for generic consumers) and `file_info` (for
the file-specific fast path).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, ClassVar, Literal, Optional

from backend.core.connectors.sources.errors import ConnectorError, ConnectorErrorKind
from backend.core.connectors.sources.provider_setup import ProviderSetupHooks
from backend.core.connectors.sources.skipped_items import SkippedItems
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.storage.base import FileInfo

if TYPE_CHECKING:
    from sqlmodel import Session

    from backend.models.connectors.configs import ConnectorConfig


class SyncMode(str, Enum):
    """How a stream should be read.

    FULL_REFRESH: iterate everything the source has, let the external
      dedup layer decide what to ingest. Used by file sources today.
    INCREMENTAL: pass the stored per-stream state back into the stream
      and emit only records past the cursor. Used by database / API
      sources via the "internal" state_mode path.
    """

    FULL_REFRESH = "full_refresh"
    INCREMENTAL = "incremental"


@dataclass
class StreamRecord:
    """A single record emitted by a stream.

    `data` is the generic payload every consumer can rely on. File
    streams additionally populate `file_info` so the existing worker
    path (which operates on `FileInfo` directly) doesn't need to
    unpack `data`. Non-file streams leave `file_info=None`.
    """

    data: dict[str, Any]
    emitted_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    file_info: Optional[FileInfo] = None


StateMode = Literal["external", "internal"]
SourceOutputKind = Literal["tables", "documents"]


class Stream(ABC):
    """A logical feed of records within a Source.

    Subclasses declare their identity via class attributes (`name`,
    `primary_key`, `cursor_field`, `state_mode`) and implement
    `read_records`. The worker iterates `read_records` and either (a)
    routes each record through the external dedup path (file streams)
    or (b) persists per-stream cursor state after each record
    (internal-state streams).
    """

    name: ClassVar[str]
    primary_key: ClassVar[str | list[str]]
    cursor_field: ClassVar[Optional[str]] = None
    state_mode: ClassVar[StateMode] = "external"
    # When False, the StreamReader's internal-state
    # branch skips the per-record ``ingest_record`` call (which writes
    # a Document) and only advances the cursor + lets ``finalize_sync``
    # consume the records via the source's accumulator. Tabular sources
    # like yahoo_finance / coingecko set this False when
    # materialize_tables is on so a 30-day price-feed sync doesn't
    # spam the artifacts gallery with 720 timestamp-named Documents.
    # Default True keeps every existing source unchanged.
    emit_documents: ClassVar[bool] = True

    @abstractmethod
    def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        """Yield records for this sync run.

        Implementations are async generators. The abstract return
        type is `AsyncIterator[StreamRecord]` because async generator
        functions produce objects that satisfy the `AsyncIterator`
        protocol, and declaring `AsyncGenerator` here breaks mypy's
        abstract-method inference (it tries to treat the body as a
        generator but there's no reachable `yield`).

        For FULL_REFRESH mode, `stream_state` is ignored (caller
        passes None). For INCREMENTAL mode, the caller passes the
        state row from `connector_stream_states`; the stream is
        responsible for filtering records past the cursor.
        """
        raise NotImplementedError

    def set_should_cancel(self, should_cancel: Optional[Callable[[], bool]]) -> None:
        """Install a best-effort cancellation callback for this sync run.

        StreamReader still owns the authoritative cancellation boundary, but
        paginated file streams can use this hook to stop before fetching the
        next upstream page instead of waiting for a complete listing.
        """
        del should_cancel

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Compute the new cursor state after emitting a record.

        Default implementation is a no-op for file streams (state_mode
        ="external") — they rely on the Documents table for dedup and
        don't persist stream-level state. Internal-state streams
        override this to advance their cursor field; the Postgres
        source provides that implementation.
        """
        return current_stream_state or {}


class Source(ProviderSetupHooks, ABC):
    """A configured connector instance.

    Subclasses own credentials + config and expose one or more streams.
    For Google Drive, one source produces one file stream. For Postgres,
    one source produces N streams (one per allowlisted table).
    """

    connector_type: ClassVar[str]
    # Declares the asset families operators should expect from a first
    # sync preview. Sources that can vary by config should override
    # ``preview_output_kinds``.
    OUTPUT_KINDS: ClassVar[tuple[SourceOutputKind, ...]] = ()

    # True when an interrupted actor invocation must replay the source from
    # its first item. The worker resets attempt-local progress before that
    # replay so an at-least-once delivery cannot report more work than exists.
    RESTARTS_FROM_BEGINNING: ClassVar[bool] = False

    # Config fields that define "what data this connector pulls" -- used
    # by the connector preview's shadow-detection (see
    # ``POST /admin/connectors/preview``) to flag two same-type
    # connectors in the same project that target overlapping data.
    # Sources where the scope can't be statically reasoned about
    # (free-form HTTP queries, etc.) leave this empty and shadow
    # detection is skipped for them.
    SCOPE_FIELDS: ClassVar[list[str]] = []

    # Declares the default ontology-mapping aggregation mode for tables
    # this source produces. Three meaningful values:
    #
    #   "row_per_entity"      -- each row IS one canonical entity. Use
    #                            for natural-entity tables (one paper,
    #                            one company, one product per row).
    #   "latest_per_identity" -- one entity per identity tuple; properties
    #                            reflect the most-recent row's values.
    #                            Use for fact tables where the same
    #                            subject is observed repeatedly and you
    #                            care about the current state.
    #   "time_series"         -- one entity per identity tuple; selected
    #                            columns become time-series property
    #                            references that resolve at query time
    #                            against the underlying DataTable. The
    #                            entity layer never holds N rows per
    #                            subject; the dataset stays the dataset.
    #   None                  -- the source can produce either shape
    #                            (Postgres tables, S3 files, HTTP APIs).
    #                            The proposer surfaces the choice point
    #                            to the operator instead of guessing.
    #
    # Why this lives on Source rather than per-mapping: connectors that
    # ALWAYS produce the same shape (CoinGecko market_chart is always
    # time-series; arXiv is always row-per-paper) shouldn't make the
    # operator re-decide every time they bind a mapping. Per-mapping
    # override stays available via ``mapping_config["aggregation"]``.
    DEFAULT_ENTITY_MODEL: ClassVar[
        Optional[Literal["row_per_entity", "latest_per_identity", "time_series"]]
    ] = None

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        """Predict the DataTable names this source will produce for a
        given config, or ``None`` if the names can't be statically
        determined (e.g. free-form HTTP queries).

        Used by the connector-preview endpoint to render the prospective
        lineage edges before save. Implementations MUST NOT perform I/O
        -- they read only the supplied ``config`` dict. Returning an
        empty list means "the config is shaped right but produces no
        tables on its own"; returning ``None`` means "names aren't
        knowable from config alone, surface them at sync time".
        """
        del config
        return None

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        """Return the asset families this config can materialize on sync.

        This powers the never-synced connector preview. It is deliberately
        config-aware because some sources are document-only, some are
        table-only, and some can emit both depending on materialization or
        file-category settings.
        """
        del config
        return cls.OUTPUT_KINDS

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        # NOTE: decrypted credentials are stored on the instance so
        # subclasses can consume them during their own __init__ (e.g.
        # building an API client). Do NOT serialize a Source via
        # `vars(source)`, `dataclasses.asdict`, or similar — that will
        # leak secrets. The custom `__repr__` below masks credentials
        # from accidental logging; anything that needs the credentials
        # should read them explicitly from `self.credentials`.
        self.credentials = credentials
        self.config = config

    @property
    def skipped_items(self) -> SkippedItems:
        """Configured items this sync could not read and skipped.

        Created on first use, so sources whose ``__init__`` predates it need
        no change. See ``skipped_items.py`` for when to skip instead of fail.
        """
        items = self.__dict__.get("_skipped_items")
        if items is None:
            items = self.__dict__["_skipped_items"] = SkippedItems()
        return items

    @property
    def chosen_names(self) -> dict[str, str]:
        """Names of the chosen items this sync read, by the id its settings store.

        Settings an agent writes often store ids alone. The worker keeps these
        in the sync summary so pages can name the items without asking the
        provider again, and the names stay current with each sync.
        """
        names = self.__dict__.get("_chosen_names")
        if names is None:
            names = self.__dict__["_chosen_names"] = {}
        return names

    def __repr__(self) -> str:
        """Repr that deliberately excludes credentials.

        Subclasses can override to add non-sensitive debug fields
        (e.g. folder_id for Drive) but MUST NOT reference
        `self.credentials`.
        """
        return f"<{type(self).__name__} connector_type={self.connector_type!r}>"

    def bind_runtime(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: "ConnectorConfig",
    ) -> None:
        """Injected by the runtime after construction.

        Sources that need a Lodge-side session during stream iteration
        (e.g. a connector that scrapes URLs sourced from an existing
        DataTable) override this to hold onto the factory and the
        connector record. The default is a no-op so every existing
        source that talks only to its upstream remains unaffected.

        The connector reference is the project-scope boundary: a
        source that reads internal state must enforce that any row it
        touches lives in ``connector.project_id``. Passing the whole
        ``ConnectorConfig`` (rather than just the id) lets sources
        also reach ``connector.id`` for source_path / metadata
        purposes without an additional DB roundtrip.

        Distinct from the ``session_factory`` already passed to
        ``finalize_sync`` / ``preview_sync``: those hooks fire after
        the stream loop, while this one is available during it.
        """
        del session_factory, connector

    def set_progress_reporter(
        self,
        reporter: Optional[Callable[[dict[str, Any]], None]],
    ) -> None:
        """Install an optional runtime progress reporter for source-native work.

        StreamReader emits progress after a record is yielded. Sources with
        long-running work before the next yield, such as Firecrawl crawl polling,
        can use this hook to keep pipeline activity logs live during that work.
        """
        del reporter

    def set_cancel_checker(self, checker: Optional[Callable[[], bool]]) -> None:
        """Install cooperative cancellation for source-native request loops."""
        del checker

    def set_runtime_context(self, context: Optional[dict[str, Any]]) -> None:
        """Install invocation context from the connector worker.

        The connector's saved config remains the source of truth for operator
        settings. Runtime context is limited to execution semantics that come
        from the caller, such as "this sync was launched by a durable stream
        trigger" versus a manual one-off preview. Sources may use it to choose
        a safer run shape, but must not require connector-specific keys.
        """
        del context

    def bind_sync_job(self, job_id: Any) -> None:
        """Bind the durable ingestion job that owns this source invocation.

        Most sources do not need job identity. Sources that checkpoint remote
        work during iteration may override this hook so a redelivered worker
        resumes only the interrupted job, never a later scheduled sync.
        """
        del job_id

    def reconcile_replayed_progress(
        self,
        prior_counts: tuple[int, int, int, int],
    ) -> tuple[int, int, int, int]:
        """Return counters that match the source's durable resume boundary."""
        if self.RESTARTS_FROM_BEGINNING and any(prior_counts):
            return (0, 0, 0, 0)
        return prior_counts

    @property
    def provider(self) -> Any:
        """Optional storage provider used by file-category handlers.

        File sources (Google Drive, OneDrive, future NAS/SMB/S3)
        override this to return their underlying `StorageProvider`
        instance so the worker can pass it to handlers that need
        `provider.read_file(path)` for byte downloads.

        Non-file sources (database, HTTP API, webhook) return None
        here — the data they yield is already in the `StreamRecord`
        and no separate byte-fetch step is needed. The worker's
        external-state branch assumes a non-None provider; the
        internal-state branch does not.
        """
        return None

    @abstractmethod
    def check_connection(self) -> tuple[bool, Optional[str]]:
        """Validate credentials and reachability.

        Returns (ok, reason). Called from the admin UI pre-sync check
        and can also be invoked by health probes. Must not raise — any
        exception caught inside is translated to `(False, reason)`.
        """
        raise NotImplementedError

    @abstractmethod
    def streams(self) -> list[Stream]:
        """Enumerate the streams this source exposes.

        Called once per sync run. May perform cheap metadata work
        (e.g. listing tables via information_schema) but MUST NOT
        fetch record data — that happens inside `Stream.read_records`.
        """
        raise NotImplementedError

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: "ConnectorConfig",
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        """Run source-specific materialization after all streams finish.

        Internal-state streams ingest records as Documents during the
        stream loop. Some API sources also expose structured artifacts
        derived from the same records (for example tables or network
        mappings). Those writes need to happen after the stream drains
        so they can use a complete, bounded in-memory batch while still
        sharing the connector sync job and lineage.

        The default is a no-op so existing sources are unchanged.
        """
        return {}

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        """Return the DataTable ``source_path`` produced for ``stream``.

        Internal-state sources that materialize rows as DataTables use this
        hook so the shared reader can detect a legacy connector table that
        predates transaction-backed storage. When that legacy table has an
        already-advanced stream cursor, the reader must bootstrap from a full
        source window instead of handing the materializer a tiny incremental
        delta and accidentally making that delta canonical.

        ``None`` means this source does not materialize the stream as a
        DataTable, so no DataTable bootstrap guard applies.
        """
        del stream
        return None

    async def preview_sync(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: "ConnectorConfig",
        streams: list[Stream],
    ) -> dict[str, Any]:
        """Return a source-specific dry-run preview for internal streams.

        File streams use the shared file preview path because their
        preview contract is based on provider file listings. Internal
        streams can override this hook to return the exact bounded
        records they would emit during sync without writing Documents
        or materialized tables.
        """
        del session_factory, connector
        return {
            "status": "no_preview_available",
            "reason": "Incremental stream sources do not support preview",
            "stream_count": len(streams),
            "stream_names": [stream.name for stream in streams],
        }

    @classmethod
    @abstractmethod
    def spec(cls) -> ConfigSpec:
        """Return the source's `ConfigSpec` for the admin UI.

        Surfaced via `GET /api/connectors/types`. Each subclass MUST
        implement this so the admin form generator has
        something to render. The spec is a classmethod because the
        admin UI lists available types before any instances exist —
        no `self.config` is available yet.
        """
        raise NotImplementedError

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        """Classify an exception into the unified error taxonomy.

        Static so callers can classify errors without instantiating
        a source — useful in code paths that catch errors before the
        source has been constructed (or that build a one-off error
        message from outside the worker). Subclasses override to map
        their SDK's exception types to the unified `ConnectorErrorKind`
        enum — see GoogleDriveSource, OneDriveSource, and
        PostgresSource for the canonical pattern.

        Default returns `kind="unknown"`, `is_terminal=False` so an
        unrecognized error is treated as transient and retried.

        A branch scope violation is the exception: it is a policy decision,
        not a fault, so it produces the identical result on every retry.
        Classifying it as transient meant a connector sync inside a branch
        fetched every file successfully and then retried a guaranteed
        rejection five times, reporting itself as "retrying after transient
        failure" the whole way. An operator, and an agent, both read that as
        an upstream problem and waited.
        """
        from backend.core.connectors.sources.errors import truncate_error_message
        from backend.core.ontology.branch_scope import BranchScopeViolation

        if isinstance(exc, BranchScopeViolation):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
                is_terminal=True,
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )


# Re-exported for type stubs and __init__ imports. ConnectorError /
# ConnectorErrorKind / ConfigSpec live in dedicated modules but are
# re-exported here so consumers that import from `.base` (the bulk
# of the code) don't need to know about the file split.
__all__ = [
    "ConfigSpec",
    "ConnectorError",
    "ConnectorErrorKind",
    "Source",
    "StateMode",
    "Stream",
    "StreamRecord",
    "SyncMode",
]
