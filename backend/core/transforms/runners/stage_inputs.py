"""Shared input-staging helper for Python transform execution.

The executor stages inputs as parquet files in a tmpdir
that the runner subprocess reads. Inputs are read through the
engine-aware ``read_datatable_arrow`` seam, which merges every
active file for native tables (so an appended table stages its
full merged state, not just the last delta) and routes iceberg
tables through the catalog snapshot (the live transaction's
``parquet_object_key`` is an ``iceberg://`` sentinel, not a real
blob). The helper is shared by normal execution and transform debugging.

Caller contract:

- Pass the resolved input list (one entry per declared input,
  each carrying ``name`` and either ``datatable`` or ``dataframe``).
- Pass the tmpdir; per-input parquet files land there.
- Pass ``error_cls`` — the exception class to raise on staging failure.
- Pass ``row_cap`` — the row count above which staging refuses
  to proceed.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Type

import pyarrow.parquet as pq
from sqlmodel import Session

from backend.core.tables.duckdb import parquet_uncompressed_bytes, write_datatable_parquet
from backend.models.tables.transactions import DataTableTransaction


@dataclass(frozen=True)
class StagedInputs:
    """Where the manifest landed, and what it will cost to read back.

    ``uncompressed_bytes`` is the decoded Arrow footprint of every staged
    input. The runner subprocess loads these files under an ``RLIMIT_AS``
    cap, so the limit has to be derived from this number: the on-disk
    parquet size understates it by the compression ratio (~6x for the
    markdown a web-fetch connector produces).
    """

    manifest_path: Path
    uncompressed_bytes: int
    rows: int
    # The table and snapshot staged for each DataTable input, by input name.
    snapshots: dict[str, tuple[uuid.UUID, uuid.UUID | None]] = field(default_factory=dict)


def format_input_snapshot_unavailable_message(
    *,
    input_name: str,
    display_name: str | None,
    datatable_id: Any,
    detail: str,
) -> str:
    """Caller-facing text for an unreadable live transaction blob.

    Keep object-storage keys and local paths out of the message, but
    include enough stable product context for a user or agent to repair
    the pipeline by rerunning the upstream transform/connector.
    """
    label = display_name or "unnamed DataTable"
    return (
        f"Input {input_name!r} ({label}, DataTable {datatable_id}) could not "
        "read its live Parquet snapshot. Rerun the upstream transform, "
        "connector, or table materialization that produces this input, then "
        f"retry this transform. Details: {detail}"
    )


def stage_inputs_to_tmpdir(
    session: Session,
    resolved: list[Any],
    tmpdir: Path,
    *,
    row_cap: int,
    too_large_message: str,
    error_cls: Type[Exception],
) -> StagedInputs:
    """Stage each ``resolved`` input as a parquet file in
    ``tmpdir`` and write the inputs.json metadata.

    Manifest paths are relative to ``tmpdir`` so a remote sandbox can relocate
    the complete job directory without leaving API-container paths embedded in
    ``inputs.json``. Returns the path to inputs.json. DataTable inputs are
    refreshed from the DB before reading ``live_transaction_id`` so a concurrent
    re-ingest that bumped the pointer between resolve-time and stage-time
    is reflected here — without the refresh, SQLModel's identity map would
    serve the stale row from cache and the executor would read the previous
    transaction's blob.
    """
    inputs_meta: list[dict[str, str]] = []
    snapshots: dict[str, tuple[uuid.UUID, uuid.UUID | None]] = {}
    total_uncompressed = 0
    total_rows = 0
    for entry in resolved:
        dt = getattr(entry, "datatable", None)
        df = getattr(entry, "dataframe", None)
        if dt is None and df is None:
            raise error_cls("Input has no staged DataFrame or DataTable.")

        parquet_path = tmpdir / f"in_{entry.name}.parquet"

        if df is not None:
            if len(df.index) > row_cap:
                raise error_cls(too_large_message)
            df.to_parquet(parquet_path, engine="pyarrow", index=False)
            total_uncompressed += _uncompressed_bytes(parquet_path)
            total_rows += len(df.index)
            inputs_meta.append({"name": entry.name, "path": parquet_path.name})
            continue

        if dt is None:
            raise error_cls("Input has no staged DataTable.")

        # Refresh the DataTable so we read the latest
        # live_transaction_id, not whatever was on the in-memory
        # row at resolve time. Concurrent ingests bump the
        # pointer; the staleness window without this refresh
        # could stage a previous transaction's blob.
        session.refresh(dt)

        if dt.live_transaction_id is None:
            raise error_cls(
                format_input_snapshot_unavailable_message(
                    input_name=entry.name,
                    display_name=getattr(dt, "display_name", None),
                    datatable_id=dt.id,
                    detail="input has no committed data",
                )
            )

        tx = session.get(DataTableTransaction, dt.live_transaction_id)
        if tx is None or tx.datatable_id != dt.id:
            raise error_cls("Input transaction missing or mismatched; cannot stage.")
        # Guard on the CUMULATIVE row count, not the live transaction's
        # row_count — for an appended table the live tx holds only the delta,
        # while the read below returns the full merged table. ``row_cap`` also
        # bounds the read as defense-in-depth against a stale count.
        if int(dt.row_count or 0) > row_cap:
            raise error_cls(too_large_message)

        # Engine-aware streamed copy: merges every active file for native
        # tables and routes iceberg tables through the catalog snapshot,
        # writing the parquet the runner subprocess reads. Streaming (rather
        # than materialising the merged Arrow table and then writing it) keeps
        # the API container's peak at one batch instead of twice the table.
        try:
            stats = write_datatable_parquet(
                session, dt, parquet_path, row_cap=row_cap, scratch_dir=tmpdir
            )
        except Exception as exc:
            raise error_cls(
                format_input_snapshot_unavailable_message(
                    input_name=entry.name,
                    display_name=getattr(dt, "display_name", None),
                    datatable_id=dt.id,
                    detail=str(exc),
                )
            ) from exc
        total_uncompressed += stats.uncompressed_bytes
        total_rows += stats.rows

        inputs_meta.append({"name": entry.name, "path": parquet_path.name})
        snapshots[entry.name] = (dt.id, dt.live_transaction_id)

    meta_path = tmpdir / "inputs.json"
    meta_path.write_text(json.dumps(inputs_meta))
    return StagedInputs(
        manifest_path=meta_path,
        uncompressed_bytes=total_uncompressed,
        rows=total_rows,
        snapshots=snapshots,
    )


def _uncompressed_bytes(parquet_path: Path) -> int:
    """Decoded Arrow footprint of a parquet file, from its footer.

    Row-group metadata carries ``total_byte_size`` (uncompressed), so this
    costs a footer read rather than a decode."""
    try:
        metadata = pq.read_metadata(parquet_path)
    except Exception:  # noqa: BLE001 - sizing is advisory, never fatal
        return 0
    return parquet_uncompressed_bytes(metadata)


__all__ = [
    "StagedInputs",
    "format_input_snapshot_unavailable_message",
    "stage_inputs_to_tmpdir",
]
