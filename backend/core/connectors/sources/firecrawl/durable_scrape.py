"""Durable URL-batch materialization shared by web retrieval connectors."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable

from backend.core.connectors.sources.tabular_sync import commit_tabular_table

if TYPE_CHECKING:
    from sqlmodel import Session

_CHECKPOINT_KEY = "firecrawl_scrape"
_CHECKPOINT_VERSION = 1
DURABLE_SCRAPE_BATCH_ITEMS = 32


def fingerprint_items(items: list[str]) -> str:
    payload = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ScrapeCheckpoint:
    job_id: uuid.UUID
    items_fingerprint: str
    total_items: int
    next_item_index: int = 0
    emitted_rows: int = 0
    successful_rows: int = 0
    error_rows: int = 0
    table_id: str | None = None
    mode: str | None = None
    batches: int = 0

    @classmethod
    def from_state(
        cls,
        state: dict[str, Any] | None,
        *,
        job_id: uuid.UUID,
        items_fingerprint: str,
        total_items: int,
        checkpoint_key: str = _CHECKPOINT_KEY,
    ) -> ScrapeCheckpoint | None:
        raw = (state or {}).get(checkpoint_key)
        if not isinstance(raw, dict) or raw.get("version") != _CHECKPOINT_VERSION:
            return None
        if raw.get("job_id") != str(job_id):
            return None
        if raw.get("items_fingerprint") != items_fingerprint:
            return None
        if raw.get("total_items") != total_items:
            return None
        try:
            checkpoint = cls(
                job_id=job_id,
                items_fingerprint=items_fingerprint,
                total_items=total_items,
                next_item_index=int(raw.get("next_item_index") or 0),
                emitted_rows=int(raw.get("emitted_rows") or 0),
                successful_rows=int(raw.get("successful_rows") or 0),
                error_rows=int(raw.get("error_rows") or 0),
                table_id=str(raw["table_id"]) if raw.get("table_id") else None,
                mode=str(raw["mode"]) if raw.get("mode") else None,
                batches=int(raw.get("batches") or 0),
            )
        except (TypeError, ValueError):
            return None
        if not 0 <= checkpoint.next_item_index <= total_items:
            return None
        if (
            min(
                checkpoint.emitted_rows,
                checkpoint.successful_rows,
                checkpoint.error_rows,
                checkpoint.batches,
            )
            < 0
        ):
            return None
        if checkpoint.successful_rows + checkpoint.error_rows != checkpoint.emitted_rows:
            return None
        if checkpoint.emitted_rows != checkpoint.next_item_index:
            return None
        return checkpoint

    def as_state(self, *, checkpoint_key: str = _CHECKPOINT_KEY) -> dict[str, Any]:
        return {
            checkpoint_key: {
                "version": _CHECKPOINT_VERSION,
                "job_id": str(self.job_id),
                "items_fingerprint": self.items_fingerprint,
                "total_items": self.total_items,
                "next_item_index": self.next_item_index,
                "emitted_rows": self.emitted_rows,
                "successful_rows": self.successful_rows,
                "error_rows": self.error_rows,
                "table_id": self.table_id,
                "mode": self.mode,
                "batches": self.batches,
            }
        }


class DurableScrapeRuntime:
    """Own URL-fetch checkpoints without retaining fetched pages in memory."""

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
        checkpoint_key: str = _CHECKPOINT_KEY,
    ) -> None:
        self._session_factory = session_factory
        self._connector = connector
        self._job_id = job_id
        self._stream_name = stream_name
        self._display_name = display_name
        self._source_path = source_path
        self._key_columns = key_columns
        self._checkpoint_key = checkpoint_key
        self._checkpoint: ScrapeCheckpoint | None = None

    def prepare(
        self,
        items: list[str],
        stream_state: dict[str, Any] | None,
    ) -> ScrapeCheckpoint:
        fingerprint = fingerprint_items(items)
        checkpoint = ScrapeCheckpoint.from_state(
            stream_state,
            job_id=self._job_id,
            items_fingerprint=fingerprint,
            total_items=len(items),
            checkpoint_key=self._checkpoint_key,
        )
        self._checkpoint = checkpoint or ScrapeCheckpoint(
            job_id=self._job_id,
            items_fingerprint=fingerprint,
            total_items=len(items),
        )
        return self._checkpoint

    def reconcile_progress(
        self,
        prior_counts: tuple[int, int, int, int],
        *,
        items: list[str],
    ) -> tuple[int, int, int, int]:
        del prior_counts
        checkpoint = ScrapeCheckpoint.from_state(
            self._load_state(),
            job_id=self._job_id,
            items_fingerprint=fingerprint_items(items),
            total_items=len(items),
            checkpoint_key=self._checkpoint_key,
        )
        if checkpoint is None:
            return (0, 0, 0, 0)
        return (
            checkpoint.successful_rows,
            0,
            checkpoint.error_rows,
            checkpoint.emitted_rows,
        )

    def commit_rows(
        self,
        rows: list[dict[str, Any]],
        *,
        final_batch: bool,
    ) -> dict[str, Any]:
        from backend.modules.asset_graph.core.downstream_policy import (
            DOWNSTREAM_POLICY_PIPELINE_DEFERRED,
        )

        return commit_tabular_table(
            session_factory=self._session_factory,
            connector=self._connector,
            rows=rows,
            display_name=self._display_name,
            source_path=self._source_path,
            key_columns=self._key_columns,
            write_mode="upsert",
            downstream_policy=None if final_batch else DOWNSTREAM_POLICY_PIPELINE_DEFERRED,
        )

    def candidate_checkpoint(
        self,
        *,
        next_item_index: int,
        emitted_rows: int,
        successful_rows: int,
        error_rows: int,
        table_summary: dict[str, Any],
    ) -> ScrapeCheckpoint:
        if self._checkpoint is None:
            raise RuntimeError("Durable URL fetch was not prepared")
        return replace(
            self._checkpoint,
            next_item_index=next_item_index,
            emitted_rows=emitted_rows,
            successful_rows=successful_rows,
            error_rows=error_rows,
            table_id=str(table_summary.get("id") or self._checkpoint.table_id or "") or None,
            mode=str(table_summary.get("mode") or self._checkpoint.mode or "") or None,
            batches=self._checkpoint.batches + 1,
        )

    def persist(self, checkpoint: ScrapeCheckpoint) -> None:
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
                    state_json=checkpoint.as_state(checkpoint_key=self._checkpoint_key),
                    tenant_id=getattr(self._connector, "tenant_id", None),
                    project_branch_id=getattr(self._connector, "project_branch_id", None),
                    updated_at=datetime.now(timezone.utc),
                )
            else:
                row.state_json = checkpoint.as_state(checkpoint_key=self._checkpoint_key)
                row.updated_at = datetime.now(timezone.utc)
            session.add(row)
            session.commit()
        self._checkpoint = checkpoint

    def summary(self) -> dict[str, Any]:
        checkpoint = self._checkpoint
        if checkpoint is None or checkpoint.table_id is None or checkpoint.emitted_rows <= 0:
            return {}
        return {
            "id": checkpoint.table_id,
            "rows": checkpoint.emitted_rows,
            "mode": checkpoint.mode or "upsert",
            "display_name": self._display_name,
            "batches": checkpoint.batches,
        }

    def _load_state(self) -> dict[str, Any]:
        from backend.models.connectors.stream_states import ConnectorStreamState

        with self._session_factory() as session:
            row = session.get(
                ConnectorStreamState,
                (self._connector.id, self._stream_name),
            )
            return dict(row.state_json) if row is not None else {}


__all__ = [
    "DURABLE_SCRAPE_BATCH_ITEMS",
    "DurableScrapeRuntime",
    "ScrapeCheckpoint",
    "fingerprint_items",
]
