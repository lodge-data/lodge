"""Stream implementation for iCloud Contacts."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, ClassVar, Optional

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode

if TYPE_CHECKING:
    from backend.core.connectors.sources.icloud_contacts.source import ICloudContactsSource


class ICloudContactsStream(Stream):
    """Single stream of normalized contact rows."""

    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: ICloudContactsSource) -> None:
        self._source = source
        self.name = "contacts"  # type: ignore[misc]
        self.primary_key = "contact_id"  # type: ignore[misc]
        self.cursor_field = None  # type: ignore[misc]
        self.emit_documents = not source._materialize_table  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        contacts = await asyncio.to_thread(self._source.fetch_contacts)
        if self._source._materialize_table:
            self._source._contacts_accumulator.extend(contacts)
        for contact in contacts:
            yield StreamRecord(data=contact, file_info=None)
