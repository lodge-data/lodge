"""SysML v2 connector: engineering models as element and relationship tables.

Reads one model, either from a SysML v2 Systems Modeling API server (project
and commit, paged through the egress guard) or from an uploaded standard-JSON
export, and materializes three DataTables:

``elements``
    One row per model element, typed by ``@type``, with name, qualified name,
    owner, documentation, and the source locator for provenance.

``relationships``
    One row per related (source, target) pair for traceability: ownership,
    typing, specialization, satisfy, verify, connections, dependencies.

``parse_issues``
    Items that could not be read, or were kept with a defect. Created only
    when there is something to report.

Rows are keyed on commit + element id, so re-syncing the same commit (or the
same file content) rewrites the same rows and a new commit adds its own.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Any, ClassVar, Optional

import anyio
import httpx
from lodge_egress import EgressError

from backend.core.connectors.sources.base import (
    Source,
    SourceOutputKind,
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    truncate_error_message,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.sysml_v2.api import (
    SysmlApiClient,
    SysmlApiError,
    SysmlDataError,
)
from backend.core.connectors.sources.sysml_v2.config import (
    SysmlConfig,
    SysmlConfigError,
    parse_config,
)
from backend.core.connectors.sources.sysml_v2.file_input import load_file
from backend.core.connectors.sources.sysml_v2.normalize import (
    NormalizedModel,
    SourceLocator,
    normalize_items,
)
from backend.core.connectors.sources.sysml_v2.spec import build_spec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.modules.object_storage import ObjectNotFoundError, ObjectStorageError

if TYPE_CHECKING:
    from sqlmodel import Session

    from backend.models.connectors.configs import ConnectorConfig

logger = logging.getLogger(__name__)

ELEMENTS_STREAM = "elements"
RELATIONSHIPS_STREAM = "relationships"
ISSUES_STREAM = "parse_issues"
_STREAMS: tuple[tuple[str, str], ...] = (
    (ELEMENTS_STREAM, "row_key"),
    (RELATIONSHIPS_STREAM, "row_key"),
    (ISSUES_STREAM, "row_key"),
)


class _SysmlStream(Stream):
    state_mode: ClassVar[StateMode] = "internal"
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: SysmlV2Source, name: str, primary_key: str) -> None:
        self._source = source
        self.name = name  # type: ignore[misc]
        self.primary_key = primary_key  # type: ignore[misc]

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        del latest_record_data
        return dict(current_stream_state or {})

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        model = await self._source.load_model()
        if model is None:
            return
        for row in self._source.rows_for(self.name, model):
            yield StreamRecord(data=row, file_info=None)


@SourceRegistry.register
class SysmlV2Source(Source):
    connector_type: ClassVar[str] = "sysml_v2"
    OUTPUT_KINDS: ClassVar[tuple[SourceOutputKind, ...]] = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = [
        "base_url",
        "project_id",
        "file_asset_id",
        "branch_id",
        "commit_id",
    ]
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        del config
        return [name for name, _ in _STREAMS]

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._cfg: SysmlConfig = parse_config(config, credentials)
        self._session_factory: Optional[Callable[[], Session]] = None
        self._connector: Optional[ConnectorConfig] = None
        self._should_cancel: Callable[[], bool] = lambda: False
        self._model: Optional[NormalizedModel] = None
        self._loaded = False
        self._report: dict[str, Any] = {}

    def bind_runtime(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: ConnectorConfig,
    ) -> None:
        self._session_factory = session_factory
        self._connector = connector

    def set_cancel_checker(self, checker: Optional[Callable[[], bool]]) -> None:
        self._should_cancel = checker or (lambda: False)

    def _client(self) -> SysmlApiClient:
        assert self._cfg.base_url is not None
        return SysmlApiClient(
            self._cfg.base_url,
            self._cfg.bearer_token,
            page_size=self._cfg.page_size,
            is_cancelled=self._should_cancel,
        )

    async def load_model(self) -> Optional[NormalizedModel]:
        """Fetch and normalize the model once per sync; None if cancelled."""

        if self._loaded:
            return self._model
        cfg = self._cfg
        if cfg.is_file:
            if self._session_factory is None or self._connector is None:
                raise SysmlConfigError("an uploaded file can only be read inside a project sync")
            assert cfg.file_asset_id is not None
            session_factory, connector, asset_id = (
                self._session_factory,
                self._connector,
                cfg.file_asset_id,
            )
            loaded = await anyio.to_thread.run_sync(
                lambda: load_file(session_factory, connector, asset_id)
            )
            locator = SourceLocator(
                source_kind="file",
                locator=f"file:{loaded.filename}",
                project_id="",
                commit_id=f"sha256-{loaded.content_hash[:16]}",
            )
            items: Optional[list[Any]] = loaded.items
        else:
            assert cfg.project_id is not None and cfg.base_url is not None
            client = self._client()
            commit_id = await client.resolve_commit(cfg.project_id, cfg.commit_id, cfg.branch_id)
            items = await client.fetch_elements(cfg.project_id, commit_id)
            locator = SourceLocator(
                source_kind="api",
                locator=f"{client.project_url(cfg.project_id)}/commits/{commit_id}",
                project_id=cfg.project_id,
                commit_id=commit_id,
            )
        if items is None:
            self._loaded = True
            return None
        self._model = normalize_items(items, locator)
        self._loaded = True
        self._report = dict(self._model.report, source_locator=locator.locator)
        logger.info("SysML v2 sync parsed %s", self._report)
        return self._model

    @staticmethod
    def rows_for(stream_name: str, model: NormalizedModel) -> list[dict[str, Any]]:
        return {
            ELEMENTS_STREAM: model.elements,
            RELATIONSHIPS_STREAM: model.relationships,
            ISSUES_STREAM: model.issues,
        }[stream_name]

    def check_connection(self) -> tuple[bool, Optional[str]]:
        try:
            if not self._cfg.is_file:
                assert self._cfg.project_id is not None
                self._client().check(self._cfg.project_id)
        except Exception as exc:
            return False, self.categorize_error(exc).message
        return True, None

    def streams(self) -> list[Stream]:
        return [_SysmlStream(source=self, name=n, primary_key=k) for n, k in _STREAMS]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        return f"{self.connector_type}:{stream.name}"

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: ConnectorConfig,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        model = self._model
        if model is None:
            return {}
        tables: list[dict[str, Any]] = []
        for name, key in _STREAMS:
            summary = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=self.rows_for(name, model),
                display_name=name,
                source_path=f"{self.connector_type}:{name}",
                key_columns=[key],
            )
            if summary:
                tables.append(summary)
        report = dict(self._report)
        self._model, self._loaded, self._report = None, False, {}
        logger.info("SysML v2 finalize_sync: connector=%s tables=%d", connector.id, len(tables))
        return {self.connector_type: {"tables": tables, "report": report}}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        message = truncate_error_message(exc)
        if isinstance(exc, SysmlApiError):
            status = exc.status
            kind = {
                401: ConnectorErrorKind.AUTH_REVOKED,
                403: ConnectorErrorKind.PERMISSION_DRIFT,
                404: ConnectorErrorKind.CONFIG_INVALID,
                400: ConnectorErrorKind.CONFIG_INVALID,
                429: ConnectorErrorKind.RATE_LIMITED,
            }.get(status)
            if kind is None:
                kind = (
                    ConnectorErrorKind.UPSTREAM_5XX if status >= 500 else ConnectorErrorKind.UNKNOWN
                )
            return ConnectorError.from_kind(kind, message=message)
        if isinstance(exc, (SysmlConfigError, EgressError, ObjectNotFoundError)):
            return ConnectorError.from_kind(ConnectorErrorKind.CONFIG_INVALID, message=message)
        if isinstance(exc, SysmlDataError):
            return ConnectorError.from_kind(ConnectorErrorKind.SCHEMA_MISMATCH, message=message)
        if isinstance(exc, ObjectStorageError):
            return ConnectorError.from_kind(ConnectorErrorKind.NETWORK, message=message)
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(ConnectorErrorKind.NETWORK, message=message)
        return ConnectorError.from_kind(ConnectorErrorKind.UNKNOWN, message=message)


__all__ = ["SysmlV2Source"]
