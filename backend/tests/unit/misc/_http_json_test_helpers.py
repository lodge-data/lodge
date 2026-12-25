"""Shared helpers for HTTP JSON connector stream tests."""

from __future__ import annotations

from backend.core.connectors.sources.base import Stream, StreamRecord, SyncMode


async def drain_stream(stream: Stream, sync_mode: SyncMode) -> list[StreamRecord]:
    """Collect all records from an async connector stream."""
    return [record async for record in stream.read_records(sync_mode)]


__all__ = ["drain_stream"]
