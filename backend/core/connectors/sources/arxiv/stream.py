"""arXiv document stream implementation."""

from __future__ import annotations

from typing import Any, AsyncIterator, Optional

from backend.core.connectors.sources.arxiv.storage import ArxivStorageProvider
from backend.core.connectors.sources.base import Stream, StreamRecord, SyncMode


class ArxivPapersStream(Stream):
    """Single arXiv file stream that yields PDF FileInfo records."""

    name = "papers"
    primary_key = "path"
    cursor_field = None
    state_mode = "external"

    def __init__(self, provider: ArxivStorageProvider) -> None:
        self._provider = provider

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        for file_info in await self._provider.list_files():
            yield StreamRecord(data=file_info.model_dump(), file_info=file_info)
