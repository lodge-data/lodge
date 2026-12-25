"""Per-stream read-dedup-dispatch loop extracted from the worker."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, NoReturn, Optional

from backend.core.connectors.preview import (
    build_existing_doc_index,
    compute_file_state,
    find_existing_doc_entry,
)
from backend.core.connectors.runtime.stream_reader_errors import SyncCancelledError
from backend.core.connectors.runtime.stream_reader_external import ExternalStreamReaderMixin
from backend.core.connectors.runtime.stream_reader_internal import InternalStreamReaderMixin
from backend.core.connectors.runtime.sync_result import SyncResult
from backend.core.connectors.sources.base import Source, Stream

__all__ = [
    "StreamReader",
    "SyncCancelledError",
    "build_existing_doc_index",
    "compute_file_state",
    "find_existing_doc_entry",
]

if TYPE_CHECKING:
    from sqlmodel import Session

    from backend.models.connectors.configs import ConnectorConfig


def _assert_never(value: NoReturn, *, context: str) -> NoReturn:
    """Static-typing safety net for the state-mode dispatch."""
    raise NotImplementedError(
        f"Unhandled StateMode {value!r} in {context}; new state modes must "
        "honor should_cancel and on_file_progress in StreamReader."
    )


class StreamReader(ExternalStreamReaderMixin, InternalStreamReaderMixin):
    """Read one stream, dedup against existing documents, dispatch handlers.

    The public class stays in this module because tests and operators patch
    ``backend.core.connectors.runtime.stream_reader`` directly. The external
    and internal state-mode implementations live in focused mixins.
    """

    def __init__(
        self,
        *,
        source: Source,
        connector: "ConnectorConfig",
        pipeline: Any,
        session_factory: Callable[[], "Session"],
        loop: Any,
        should_cancel: Optional[Callable[[], bool]] = None,
        on_listing_progress: Optional[Callable[["SyncResult"], None]] = None,
        on_file_progress: Optional[Callable[["SyncResult"], None]] = None,
        on_extraction_progress: Optional[
            Callable[[str, dict[str, Any], "SyncResult"], None]
        ] = None,
        reprocess: bool = False,
    ) -> None:
        self._source = source
        self._connector = connector
        self._pipeline = pipeline
        self._session_factory = session_factory
        self._loop = loop
        self._should_cancel = should_cancel
        self._on_listing_progress = on_listing_progress
        self._on_file_progress = on_file_progress
        self._on_extraction_progress = on_extraction_progress
        # Treat files the source reports unchanged as modified, so a sync
        # re-ingests them (a renderer fix reaches documents with no new data).
        self._reprocess = reprocess

    async def read_stream(
        self,
        stream: Stream,
        pipeline_ops_factory: Callable[[int], Any],
    ) -> SyncResult:
        """Drain one stream and dispatch it through the right state-mode path."""
        if stream.state_mode == "internal":
            return await self._read_internal_state_stream(stream, pipeline_ops_factory)
        if stream.state_mode == "external":
            return await self._read_external_state_stream(stream, pipeline_ops_factory)
        _assert_never(stream.state_mode, context="StreamReader.read_stream")
