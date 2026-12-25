"""Durable page commits for paginated HTTP dataset syncs."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from itertools import islice
from typing import TYPE_CHECKING, Any, Callable, Iterable

from backend.core.connectors.sources.http_dataset.records import SHEET_POSITION_COLUMN
from backend.core.connectors.sources.tabular_sync import (
    TabularCommitSummary,
    commit_tabular_table,
)

if TYPE_CHECKING:
    from sqlmodel import Session

_CHECKPOINT_KEY = "http_dataset_pages"
_CHECKPOINT_VERSION = 1


def plan_fingerprint(payload: dict[str, Any]) -> str:
    """Identify the query and row-shaping contract without storing its values."""

    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class PageCheckpoint:
    """Last page boundary durably represented in the connector table."""

    sync_id: uuid.UUID
    started_job_id: uuid.UUID
    last_job_id: uuid.UUID
    plan_fingerprint: str
    combination_count: int
    next_combination_index: int = 0
    next_page_index: int = 0
    next_cursor: Any = None
    downloaded_bytes: int = 0
    rows: int = 0
    pages: int = 0
    mode: str | None = None
    batches: int = 0
    complete: bool = False
    # Window dates whose file was missing and skipped (date_window.missing).
    skipped: tuple[str, ...] = ()

    @classmethod
    def from_state(
        cls,
        state: dict[str, Any] | None,
        *,
        fingerprint: str,
        combination_count: int,
    ) -> PageCheckpoint | None:
        raw = (state or {}).get(_CHECKPOINT_KEY)
        if not isinstance(raw, dict) or raw.get("version") != _CHECKPOINT_VERSION:
            return None
        if raw.get("plan_fingerprint") != fingerprint:
            return None
        if raw.get("combination_count") != combination_count:
            return None
        try:
            checkpoint = cls(
                sync_id=uuid.UUID(str(raw["sync_id"])),
                started_job_id=uuid.UUID(str(raw["started_job_id"])),
                last_job_id=uuid.UUID(str(raw["last_job_id"])),
                plan_fingerprint=fingerprint,
                combination_count=combination_count,
                next_combination_index=int(raw.get("next_combination_index") or 0),
                next_page_index=int(raw.get("next_page_index") or 0),
                next_cursor=raw.get("next_cursor"),
                downloaded_bytes=int(raw.get("downloaded_bytes") or 0),
                rows=int(raw.get("rows") or 0),
                pages=int(raw.get("pages") or 0),
                mode=str(raw["mode"]) if raw.get("mode") else None,
                batches=int(raw.get("batches") or 0),
                complete=raw.get("complete") is True,
                skipped=tuple(str(day) for day in raw.get("skipped") or ()),
            )
        except (KeyError, TypeError, ValueError):
            return None
        if not 0 <= checkpoint.next_combination_index <= combination_count:
            return None
        if (
            min(
                checkpoint.next_page_index,
                checkpoint.downloaded_bytes,
                checkpoint.rows,
                checkpoint.pages,
                checkpoint.batches,
            )
            < 0
        ):
            return None
        if checkpoint.complete and checkpoint.next_combination_index != combination_count:
            return None
        if not checkpoint.complete and checkpoint.next_combination_index >= combination_count:
            return None
        return checkpoint

    def as_state(self) -> dict[str, Any]:
        state: dict[str, Any] = {
            _CHECKPOINT_KEY: {
                "version": _CHECKPOINT_VERSION,
                "sync_id": str(self.sync_id),
                "started_job_id": str(self.started_job_id),
                "last_job_id": str(self.last_job_id),
                "plan_fingerprint": self.plan_fingerprint,
                "combination_count": self.combination_count,
                "next_combination_index": self.next_combination_index,
                "next_page_index": self.next_page_index,
                "next_cursor": self.next_cursor,
                "downloaded_bytes": self.downloaded_bytes,
                "rows": self.rows,
                "pages": self.pages,
                "mode": self.mode,
                "batches": self.batches,
                "complete": self.complete,
            }
        }
        if self.skipped:
            state[_CHECKPOINT_KEY]["skipped"] = list(self.skipped)
        return state


class DurablePageRuntime:
    """Commit each fetched page before allowing the upstream cursor to advance."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: Any,
        job_id: uuid.UUID,
        stream_name: str,
        display_name: str,
        source_path: str,
        key_columns: list[str],
        fingerprint: str,
        combination_count: int,
        batch_rows: int,
    ) -> None:
        self._session_factory = session_factory
        self._connector = connector
        self._job_id = job_id
        self._stream_name = stream_name
        self._display_name = display_name
        self._source_path = source_path
        self._key_columns = key_columns
        self._fingerprint = fingerprint
        self._combination_count = combination_count
        self._batch_rows = batch_rows
        self._checkpoint: PageCheckpoint | None = None
        self._persisted: PageCheckpoint | None = None
        self._pending_rows: list[dict[str, Any]] = []

    def prepare(self, state: dict[str, Any] | None) -> PageCheckpoint:
        checkpoint = PageCheckpoint.from_state(
            state,
            fingerprint=self._fingerprint,
            combination_count=self._combination_count,
        )
        if checkpoint is None or checkpoint.complete:
            checkpoint = PageCheckpoint(
                sync_id=uuid.uuid4(),
                started_job_id=self._job_id,
                last_job_id=self._job_id,
                plan_fingerprint=self._fingerprint,
                combination_count=self._combination_count,
            )
        elif checkpoint.last_job_id != self._job_id:
            checkpoint = replace(checkpoint, last_job_id=self._job_id)
        self._checkpoint = checkpoint
        self._persisted = checkpoint
        return checkpoint

    def persisted_state(self) -> dict[str, Any]:
        """State of the last checkpoint whose rows are actually committed.

        Buffering makes ``commit_page``'s return value optimistic: its rows
        may still be sitting in the pending buffer. Anything that persists
        stream state through another channel (``pending_stream_states`` at
        stream end) must use THIS, or a cancelled run would durably record a
        cursor whose pages were never committed and skip them on resume.
        """
        checkpoint = self._persisted or self._require_checkpoint()
        return checkpoint.as_state()

    def reconcile_progress(
        self,
        prior_counts: tuple[int, int, int, int],
    ) -> tuple[int, int, int, int]:
        checkpoint = self._load_checkpoint()
        if checkpoint is None or checkpoint.complete:
            return (0, 0, 0, 0) if any(prior_counts) else prior_counts
        return (checkpoint.rows, 0, 0, checkpoint.rows)

    def commit_page(
        self,
        rows: Iterable[dict[str, Any]],
        *,
        downloaded_bytes: int,
        next_combination_index: int,
        next_page_index: int,
        next_cursor: Any,
        complete: bool,
        skipped: tuple[str, ...] | None = None,
    ) -> PageCheckpoint:
        """Buffer one fetched page; commit and persist every ``batch_rows``.

        Committing every fetched page produced one table file per provider
        page (1000-row parquets by the thousands) and one upsert commit per
        page — the write amplification behind the Aug 30 2026 sync slowness.
        Pages now accumulate until ``batch_rows`` rows (or stream
        completion), then one flush commits the rows and persists the cursor
        checkpoint for the LAST buffered page, in that order.

        Durability is unchanged: the checkpoint only ever advances after its
        rows are committed, so a crash mid-buffer loses no data — the resume
        re-fetches from the last persisted cursor and the idempotent
        key-column upserts absorb the overlap. The trade is bounded re-fetch
        work after a crash (at most ``batch_rows`` rows of pages) instead of
        one page.
        """
        checkpoint = self._require_checkpoint()
        page_rows = list(rows)
        self._pending_rows.extend(page_rows)
        candidate = replace(
            checkpoint,
            next_combination_index=next_combination_index,
            next_page_index=next_page_index,
            next_cursor=next_cursor,
            downloaded_bytes=downloaded_bytes,
            rows=checkpoint.rows + len(page_rows),
            pages=checkpoint.pages + (1 if page_rows else 0),
            complete=complete,
            skipped=checkpoint.skipped if skipped is None else skipped,
        )
        if len(self._pending_rows) >= self._batch_rows or complete:
            candidate = self._flush(candidate)
        else:
            # Track fetch progress in memory only; the durable row still
            # points at the last flushed cursor until the next flush.
            self._checkpoint = candidate
        return candidate

    def _flush(self, candidate: PageCheckpoint) -> PageCheckpoint:
        table_summary = TabularCommitSummary(
            rows=candidate.rows,
            mode=candidate.mode,
            display_name=self._display_name,
            batches=candidate.batches,
        )
        iterator = iter(self._pending_rows)
        while batch := list(islice(iterator, self._batch_rows)):
            summary = commit_tabular_table(
                session_factory=self._session_factory,
                connector=self._connector,
                rows=batch,
                display_name=self._display_name,
                source_path=self._source_path,
                key_columns=self._key_columns,
                write_mode="upsert",
                idempotency_scope=str(candidate.sync_id),
                enqueue_compaction=False,
                lodge_columns=frozenset({SHEET_POSITION_COLUMN}),
            )
            table_summary.add(summary, reason="rows")
        self._pending_rows = []
        candidate = replace(
            candidate,
            mode=table_summary.mode,
            batches=table_summary.batches,
        )
        self.persist(candidate)
        return candidate

    def persist(self, checkpoint: PageCheckpoint) -> None:
        from backend.models.connectors.stream_states import ConnectorStreamState

        with self._session_factory() as session:
            row = session.get(
                ConnectorStreamState,
                (self._connector.id, self._stream_name),
            )
            if row is None:
                row = ConnectorStreamState(
                    connector_id=self._connector.id,
                    stream_name=self._stream_name,
                    state_json=checkpoint.as_state(),
                    tenant_id=getattr(self._connector, "tenant_id", None),
                    project_branch_id=getattr(self._connector, "project_branch_id", None),
                    updated_at=datetime.now(timezone.utc),
                )
            else:
                row.state_json = checkpoint.as_state()
                row.updated_at = datetime.now(timezone.utc)
            session.add(row)
            session.commit()
        self._checkpoint = checkpoint
        self._persisted = checkpoint

    def summary(self) -> dict[str, Any]:
        checkpoint = self._checkpoint
        if checkpoint is None or checkpoint.rows <= 0:
            return {}
        from sqlmodel import col, select

        from backend.models.tables.data_tables import DataTable

        with self._session_factory() as session:
            table = session.scalars(
                select(DataTable).where(
                    DataTable.connector_config_id == self._connector.id,
                    DataTable.project_id == self._connector.project_id,
                    DataTable.project_branch_id
                    == getattr(self._connector, "project_branch_id", None),
                    DataTable.source_path == self._source_path,
                    col(DataTable.archived_at).is_(None),
                )
            ).first()
        if table is None:
            return {}
        return {
            "id": str(table.id),
            "rows": checkpoint.rows,
            "mode": checkpoint.mode or "append",
            "display_name": self._display_name,
            "batches": checkpoint.batches,
        }

    @property
    def checkpoint(self) -> PageCheckpoint | None:
        return self._checkpoint

    def _require_checkpoint(self) -> PageCheckpoint:
        if self._checkpoint is None:
            raise RuntimeError("Durable HTTP dataset pagination was not prepared")
        return self._checkpoint

    def _load_checkpoint(self) -> PageCheckpoint | None:
        from backend.models.connectors.stream_states import ConnectorStreamState

        with self._session_factory() as session:
            row = session.get(
                ConnectorStreamState,
                (self._connector.id, self._stream_name),
            )
            state = dict(row.state_json) if row is not None else {}
        return PageCheckpoint.from_state(
            state,
            fingerprint=self._fingerprint,
            combination_count=self._combination_count,
        )


__all__ = [
    "DurablePageRuntime",
    "PageCheckpoint",
    "plan_fingerprint",
]
