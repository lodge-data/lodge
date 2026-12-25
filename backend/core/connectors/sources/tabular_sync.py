"""Shared finalize_sync upsert helper for table-emitting connector sources.

Every connector whose ``finalize_sync`` materializes accumulated rows
into a DataTable runs the same dance:

1. Build a DataFrame from the row list.
2. Look up an existing DataTable by ``(connector_config_id, source_path)``.
3. First sync (no existing row, or no live transaction yet)
   -> ``create_table_from_dataframe``, stamp ``pk_columns``, commit.
4. Subsequent syncs -> ``commit_upsert`` with an ISO-timestamped
   idempotency key, commit.
5. Return a per-table summary dict.

``commit_tabular_table`` collapses that dance into one call.
Single-table connectors (rss_atom, hackernews, fred, ...) call it
once. Multi-table connectors (coingecko, yahoo_finance, ...) call it
in a loop over their per-stream accumulators and concatenate the
returned summaries into their result envelope.

The helper does NOT clear the caller's row list -- the caller owns
its accumulator's lifecycle, which is normally a single-call
``self._accumulator.clear()`` after this returns.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Literal

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)


def _sync_idempotency_key(*parts: str) -> str:
    """Return a stable transaction key within the persisted 128-byte limit."""

    digest = hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()
    return f"sync:{digest}"


@dataclass
class TabularCommitSummary:
    id: str | None = None
    rows: int = 0
    mode: str | None = None
    display_name: str | None = None
    batches: int = 0
    flush_reasons: list[str] | None = None

    def add(self, summary: dict[str, Any], *, reason: str) -> None:
        if not summary:
            return
        self.id = str(summary["id"])
        self.rows += int(summary.get("rows") or 0)
        self.display_name = str(summary.get("display_name") or self.display_name or "")
        self.batches += 1
        reasons = list(self.flush_reasons or [])
        reasons.append(reason)
        self.flush_reasons = reasons
        mode = str(summary.get("mode") or "")
        if self.mode is None:
            self.mode = mode
        elif mode and mode != self.mode:
            self.mode = "append"

    def as_dict(self) -> dict[str, Any]:
        if self.id is None or self.rows <= 0:
            return {}
        return {
            "id": self.id,
            "rows": self.rows,
            "mode": self.mode or "append",
            "display_name": self.display_name or "",
            "batches": self.batches,
            "flush_reasons": list(self.flush_reasons or []),
        }


class TabularAppendBuffer:
    """Bounded append buffer for live table-producing connectors."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: Any,
        display_name: str,
        source_path: str,
        key_columns: list[str],
        flush_rows: int | None = None,
        flush_bytes: int | None = None,
        flush_seconds: float | None = None,
        monotonic: Callable[[], float] | None = None,
    ) -> None:
        from backend.config import settings

        self._session_factory = session_factory
        self._connector = connector
        self._display_name = display_name
        self._source_path = source_path
        self._key_columns = key_columns
        self._flush_rows = max(1, int(flush_rows or settings.live_table_append_flush_rows))
        self._flush_bytes = max(1, int(flush_bytes or settings.live_table_append_flush_bytes))
        self._flush_seconds = max(
            0.0,
            float(
                settings.live_table_append_flush_seconds if flush_seconds is None else flush_seconds
            ),
        )
        self._monotonic = monotonic or time.monotonic
        self._batch_started_at = self._monotonic()
        self._estimated_bytes = 0
        self._rows: list[dict[str, Any]] = []
        self._summary = TabularCommitSummary(display_name=display_name)

    @property
    def row_count(self) -> int:
        return self._summary.rows + len(self._rows)

    def append(self, row: dict[str, Any]) -> dict[str, Any]:
        self._rows.append(row)
        self._estimated_bytes += _row_estimated_json_bytes(row)
        reason = self._flush_reason()
        if reason is not None:
            return self.flush(reason=reason)
        return {}

    def flush(self, *, reason: str = "finalize") -> dict[str, Any]:
        if not self._rows:
            return {}
        rows = self._rows
        self._rows = []
        self._estimated_bytes = 0
        self._batch_started_at = self._monotonic()
        summary = commit_tabular_table(
            session_factory=self._session_factory,
            connector=self._connector,
            rows=rows,
            display_name=self._display_name,
            source_path=self._source_path,
            key_columns=self._key_columns,
            write_mode="append",
        )
        self._summary.add(summary, reason=reason)
        return summary

    def summary(self) -> dict[str, Any]:
        self.flush(reason="finalize")
        return self._summary.as_dict()

    def _flush_reason(self) -> str | None:
        if len(self._rows) >= self._flush_rows:
            return "rows"
        if self._estimated_bytes >= self._flush_bytes:
            return "bytes"
        elapsed = self._monotonic() - self._batch_started_at
        if self._flush_seconds > 0 and elapsed >= self._flush_seconds:
            return "time"
        return None


def commit_tabular_table(
    *,
    session_factory: Callable[[], "Session"],
    connector: Any,
    rows: list[dict[str, Any]],
    display_name: str,
    source_path: str,
    key_columns: list[str],
    write_mode: Literal["upsert", "append"] = "upsert",
    idempotency_scope: str | None = None,
    enqueue_compaction: bool = True,
    downstream_policy: str | None = None,
    lodge_columns: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Commit a list of row dicts as one DataTable; return the summary.

    ``lodge_columns`` names the Lodge-internal columns the connector itself
    stamped (a downloaded row's sheet position). They keep their reserved
    names; every other column is sanitized, so a source column spelled like
    one of Lodge's own (``__row_id``, an access tuple) stays user data.

    Returns ``{}`` when ``rows`` is empty. Otherwise returns a dict
    with ``id`` (str), ``rows`` (int), ``mode`` (``"snapshot"`` or
    ``"upsert"``), and ``display_name`` (str). The shape matches what
    each connector's ``finalize_sync`` previously placed in its
    ``result["<connector_type>"]["tables"]`` list.

    Identifies an existing DataTable for this connector via the
    ``(connector_config_id, source_path)`` pair. First sync (no
    matching row OR a stub row with no committed transaction) takes
    the ``create_table_from_dataframe`` path and stamps ``pk_columns``;
    subsequent syncs upsert by ``key_columns`` by default. Connector syncs
    preserve rows that are absent from the current response: matching source
    keys are updated and new keys are appended. Append-only streams may pass
    ``write_mode="append"`` when their cursor guarantees rows are new; those
    commits use a deterministic batch idempotency key so worker retries do not
    duplicate a successfully committed live batch.
    """

    if not rows:
        return {}

    import pandas as pd
    from sqlmodel import col, select

    from backend.core.ontology.branch_scope import current_project_branch_id
    from backend.core.tables.ingestion.core import (
        build_schema_snapshot,
        create_table_from_dataframe,
        sanitize_and_deduplicate_columns,
    )
    from backend.models.tables.data_tables import DataTable
    from backend.modules.project_branches.copy_on_write import logical_resource_ids_for_branch

    df = pd.DataFrame(rows)
    raw_columns = [str(column) for column in df.columns]
    # Columns the connector stamped keep their reserved names; sanitizing would
    # strip the leading underscores and turn them into user columns.
    user_columns = [column for column in raw_columns if column not in lodge_columns]
    column_renames = {column: column for column in raw_columns}
    column_renames.update(
        zip(user_columns, sanitize_and_deduplicate_columns(user_columns), strict=True)
    )
    df.columns = [column_renames[column] for column in raw_columns]
    sanitized_key_columns = [column_renames.get(str(column), str(column)) for column in key_columns]

    schema_snapshot = build_schema_snapshot(df)
    with session_factory() as session:
        connector_id = connector.id
        branch_id = current_project_branch_id()
        if branch_id is not None:
            logical_ids = logical_resource_ids_for_branch(
                session,
                branch_id=branch_id,
                project_id=connector.project_id,
                resource_kind="connector",
                resource_ids={connector_id},
            )
            connector_id = logical_ids.get(connector_id, connector_id)
        existing = session.scalars(
            select(DataTable).where(
                DataTable.project_id == connector.project_id,
                DataTable.connector_config_id == connector_id,
                DataTable.source_path == source_path,
                col(DataTable.archived_at).is_(None),
            )
        ).first()
        stub_id = existing.id if existing is not None else None
        live_id = existing.id if existing is not None and existing.live_transaction_id else None

    if live_id is None:
        physical_name_hint = _connector_physical_name_hint(
            connector_id=str(connector_id),
            source_path=source_path,
            display_name=display_name,
        )
        with session_factory() as session:
            dt = create_table_from_dataframe(
                session=session,
                project_id=connector.project_id,
                display_name=display_name,
                df=df,
                source_filename=source_path,
                connector_config_id=connector_id,
                source_path=source_path,
                physical_name_hint=physical_name_hint,
                target_datatable_id=stub_id,
                downstream_policy=downstream_policy,
            )
            if dt.pk_columns is None:
                dt.pk_columns = sanitized_key_columns
                session.add(dt)
            session.commit()
            table_id = dt.id
        return {
            "id": str(table_id),
            "rows": len(df),
            "mode": "snapshot",
            "display_name": display_name,
        }

    if write_mode not in ("upsert", "append"):
        raise ValueError("write_mode must be 'upsert' or 'append'")
    table_digest = hashlib.sha256(f"{source_path}\0{display_name}".encode("utf-8")).hexdigest()[:16]
    idempotency_key = _sync_idempotency_key(
        str(connector_id),
        table_digest,
        idempotency_scope or "",
        write_mode,
        _batch_digest(df, key_columns=sanitized_key_columns),
    )
    committed_table_id = _commit_staged_rows(
        session_factory=session_factory,
        datatable_id=live_id,
        df=df,
        schema_snapshot=schema_snapshot,
        key_columns=sanitized_key_columns,
        write_mode=write_mode,
        idempotency_key=idempotency_key,
        display_name=display_name,
        enqueue_compaction=enqueue_compaction,
        downstream_policy=downstream_policy,
    )
    return {
        "id": str(committed_table_id),
        "rows": len(df),
        "mode": write_mode,
        "display_name": display_name,
    }


# Another writer (a concurrent sync, compaction) can move the active-file set
# between staging and the locked commit; each retry re-stages against the
# fresh set with the key-index cache already warm, so a bounded number of
# attempts is enough and a persistent conflict surfaces as a real error.
_STAGED_COMMIT_ATTEMPTS = 3


def _commit_staged_rows(
    *,
    session_factory: Callable[[], "Session"],
    datatable_id: uuid.UUID,
    df: Any,
    schema_snapshot: list[dict],
    key_columns: list[str],
    write_mode: Literal["upsert", "append"],
    idempotency_key: str,
    display_name: str,
    enqueue_compaction: bool,
    downstream_policy: str | None,
) -> uuid.UUID:
    """Commit a native staged batch or an Iceberg catalog batch.

    Native Parquet writes are staged before the transaction to keep its
    advisory lock short. Iceberg owns its write through the catalog and
    rejects native staging.
    """
    from backend.core.tables.transactions import commit_append, commit_upsert
    from backend.core.tables.transactions.common import _find_existing_transaction
    from backend.core.tables.transactions.staging import (
        StagedParquet,
        StagedUpsert,
        StagedWriteStale,
        resolve_commit_target,
        stage_parquet,
        stage_upsert,
    )
    from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG

    target = resolve_commit_target(
        session_factory,
        datatable_id=datatable_id,
        action=f"{write_mode} rows into it",
    )
    with session_factory() as session:
        already_committed = _find_existing_transaction(
            session,
            datatable_id=target.datatable_id,
            idempotency_key=idempotency_key,
        )
    if already_committed is not None:
        # A worker retry replays batches it already committed; skip the
        # blob writes rather than staging orphans the dedup would ignore.
        return target.datatable_id
    staged_parquet: StagedParquet | None = None
    for attempt in range(1, _STAGED_COMMIT_ATTEMPTS + 1):
        staged: StagedParquet | StagedUpsert | None
        if target.storage_format == STORAGE_FORMAT_ICEBERG:
            staged = None
        elif write_mode == "append":
            staged = staged_parquet = stage_parquet(df, target)
        else:
            staged = stage_upsert(
                session_factory,
                target=target,
                df=df,
                key_columns=key_columns,
                parquet=staged_parquet,
            )
            staged_parquet = staged.parquet
        with session_factory() as session:
            try:
                if write_mode == "upsert":
                    commit_upsert(
                        session,
                        datatable_id=target.datatable_id,
                        df=df,
                        schema_snapshot=schema_snapshot,
                        key_columns=key_columns,
                        idempotency_key=idempotency_key,
                        message=f"connector sync table={display_name}",
                        snapshot_on_missing_files=False,
                        downstream_policy=downstream_policy,
                        staged=staged if isinstance(staged, StagedUpsert) else None,
                    )
                else:
                    commit_append(
                        session,
                        datatable_id=target.datatable_id,
                        df=df,
                        schema_snapshot=schema_snapshot,
                        idempotency_key=idempotency_key,
                        message=f"connector sync append table={display_name}",
                        enqueue_compaction=enqueue_compaction,
                        downstream_policy=downstream_policy,
                        staged=staged if isinstance(staged, StagedParquet) else None,
                    )
                session.commit()
                return target.datatable_id
            except StagedWriteStale as exc:
                session.rollback()
                if attempt == _STAGED_COMMIT_ATTEMPTS:
                    raise
                logger.info(
                    "restaging connector batch for datatable=%s after attempt %d: %s",
                    target.datatable_id,
                    attempt,
                    exc,
                )
    raise RuntimeError("Connector table commit finished without a result")


def _batch_digest(df, *, key_columns: list[str]) -> str:
    columns = [str(column) for column in df.columns]
    ordered_columns = [column for column in key_columns if column in columns] + [
        column for column in columns if column not in key_columns
    ]
    records = df[ordered_columns].to_dict(orient="records")
    encoded_rows = [
        json.dumps(record, sort_keys=True, separators=(",", ":"), default=str) for record in records
    ]
    payload = "\n".join(sorted(encoded_rows))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _row_estimated_json_bytes(row: dict[str, Any]) -> int:
    return len(json.dumps(row, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8"))


def _connector_physical_name_hint(
    *,
    connector_id: str,
    source_path: str,
    display_name: str,
) -> str:
    """Stable hidden table-name seed for connector-owned DataTables.

    Multiple connector configs and project branches can legitimately emit
    the same display and stream names. The physical table-name seed must
    preserve both identities or a connector/branch collides before it can
    create its own DataTable row.
    """

    from backend.core.ontology.branch_scope import current_project_branch_id

    branch_id = current_project_branch_id()
    identity = f"{connector_id}\0{source_path}\0{branch_id or 'main'}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    # build_data_table_name truncates its input to 40 characters. Keep the
    # identity first so long operator-facing names cannot truncate away the
    # connector/branch namespace and collide on pg_table_name.
    return f"{digest} {display_name}"


__all__ = ["TabularAppendBuffer", "commit_tabular_table"]
