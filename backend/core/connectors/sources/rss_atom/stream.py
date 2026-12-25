"""Stream implementation for RSS / Atom connector entries."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.rss_atom.records import _row_from_entry, _stringify

if TYPE_CHECKING:
    from backend.core.connectors.sources.rss_atom.source import RSSAtomSource

logger = logging.getLogger(__name__)


class RSSAtomEntriesStream(Stream):
    """Single stream that fans out across all configured feeds."""

    state_mode: ClassVar[StateMode] = "internal"
    cursor_field: ClassVar[Optional[str]] = "published_at"
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: RSSAtomSource) -> None:
        self._source = source
        self.name = source._output_table_name  # type: ignore[misc]
        self.primary_key = ["feed_url", "entry_id"]  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        feed_urls = self._source._resolve_feed_urls()
        if not feed_urls:
            logger.warning(
                "rss_atom: no feed URLs resolved (seed_mode=%s); nothing to sync",
                self._source._seed_mode,
            )
            return

        existing_state = (stream_state or {}).get("feeds") or {}
        if not isinstance(existing_state, dict):
            existing_state = {}
        pending_state: dict[str, dict[str, Any]] = {
            url: dict(meta) for url, meta in existing_state.items() if isinstance(meta, dict)
        }
        # Intentional aliasing: ``pending_state`` is mutated in-place below,
        # and ``get_updated_state`` reads the same dict via the source attribute.
        self._source._pending_feeds_state = pending_state

        initial_floor_iso = (
            datetime.now(timezone.utc) - timedelta(days=self._source._initial_lookback_days)
        ).isoformat()

        from lodge_egress import AsyncGuardedTransport

        async with httpx.AsyncClient(
            timeout=self._source._timeout_seconds,
            headers={"User-Agent": self._source._user_agent},
            transport=AsyncGuardedTransport(),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            for feed_url in feed_urls:
                content = await self._source._fetch_feed_bytes(client, feed_url)
                if content is None:
                    continue
                try:
                    parsed = await self._source._parse_feed_bytes(content)
                except Exception as exc:  # noqa: BLE001 - one unreadable feed must not stop the rest
                    self._source._skip_feed(
                        feed_url,
                        f"The feed could not be read as RSS or Atom ({type(exc).__name__}). "
                        "Check that the URL points at the feed itself.",
                    )
                    continue

                fetched_at = datetime.now(timezone.utc).isoformat()
                feed_meta = getattr(parsed, "feed", None)
                feed_title = (
                    _stringify(getattr(feed_meta, "title", None)) if feed_meta is not None else None
                )
                entries = getattr(parsed, "entries", None) or []

                prior_cursor = pending_state.get(feed_url, {}).get("published_at")
                is_first_sync_for_feed = prior_cursor is None
                emitted_for_feed = 0
                latest_published_seen: Optional[str] = prior_cursor

                for entry in entries:
                    if emitted_for_feed >= self._source._max_entries_per_feed:
                        break
                    row = _row_from_entry(
                        feed_url=feed_url,
                        feed_title=feed_title,
                        entry=entry,
                        fetched_at=fetched_at,
                    )
                    published = row["published_at"]

                    if prior_cursor is not None and published is not None:
                        if published <= prior_cursor:
                            continue
                    if (
                        is_first_sync_for_feed
                        and published is not None
                        and published < initial_floor_iso
                    ):
                        continue

                    self._source._accumulator.append(row)
                    emitted_for_feed += 1

                    if published is not None and (
                        latest_published_seen is None or published > latest_published_seen
                    ):
                        latest_published_seen = published
                        pending_state[feed_url] = {
                            **pending_state.get(feed_url, {}),
                            "published_at": published,
                        }
                    yield StreamRecord(data=row, file_info=None)

                if is_first_sync_for_feed and feed_url not in pending_state:
                    pending_state[feed_url] = {
                        "published_at": initial_floor_iso,
                    }

            self._source.raise_if_no_feed_readable(feed_urls)

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        del latest_record_data
        pending = getattr(self._source, "_pending_feeds_state", None)
        if pending is None:
            return current_stream_state or {}
        return {"feeds": pending}
