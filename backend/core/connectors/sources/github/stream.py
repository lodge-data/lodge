"""GitHub repository issues stream implementation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.github.config import _PAGE_LIMIT
from backend.core.connectors.sources.github.records import _row_from_issue

if TYPE_CHECKING:
    from backend.core.connectors.sources.github.source import GitHubSource


class GitHubRepoIssuesStream(Stream):
    """One stream per configured repository."""

    state_mode: ClassVar[StateMode] = "internal"
    cursor_field: ClassVar[Optional[str]] = "updated_at"
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: GitHubSource, repo: str) -> None:
        self._source = source
        self._repo = repo
        self.name = repo  # type: ignore[misc]
        self.primary_key = ["repo", "number"]  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        prior_cursor: Optional[str] = (stream_state or {}).get("since")
        latest_updated_at: Optional[str] = prior_cursor

        async with httpx.AsyncClient(
            timeout=self._source._timeout_seconds,
            follow_redirects=True,
        ) as client:
            emitted = 0
            page = 1
            synced_at = datetime.now(timezone.utc).isoformat()

            while emitted < self._source._max_issues_per_repo:
                client.headers.update(self._source._auth_headers())
                issues = await self._source._fetch_issues_page(
                    client, self._repo, prior_cursor, page
                )
                if issues is None:
                    return
                if not issues:
                    break
                for issue in issues:
                    if emitted >= self._source._max_issues_per_repo:
                        break
                    row = _row_from_issue(repo=self._repo, issue=issue, synced_at=synced_at)
                    if row is None:
                        continue
                    updated_at = row.get("updated_at")
                    self._source._accumulator.append(row)
                    emitted += 1
                    if isinstance(updated_at, str) and (
                        latest_updated_at is None or updated_at > latest_updated_at
                    ):
                        latest_updated_at = updated_at
                        self._source._pending_state[self._repo] = {"since": latest_updated_at}
                    yield StreamRecord(data=row, file_info=None)
                if len(issues) < _PAGE_LIMIT:
                    break
                page += 1

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        del latest_record_data
        pending = self._source._pending_state.get(self._repo)
        if pending is None:
            return current_stream_state or {}
        return pending
