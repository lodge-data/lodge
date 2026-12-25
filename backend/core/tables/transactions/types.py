"""Shared return and error types for DataTable transactions."""

from __future__ import annotations

import uuid
from typing import NamedTuple, Optional


class TransactionCommitError(Exception):
    """Raised when a DataTable transaction commit or read cannot proceed."""


class CommittedTransaction(NamedTuple):
    """Return shape for DataTable commit operations."""

    transaction_id: uuid.UUID
    parquet_object_key: str
    row_count: int
    #: True when the rows equalled the head snapshot, so nothing was written and
    #: ``transaction_id`` is that existing head.
    unchanged: bool = False


class CompactionResult(NamedTuple):
    """Return shape for DataTable compaction attempts."""

    transaction_id: Optional[uuid.UUID]
    snapshot_object_key: Optional[str]
    files_compacted: int
    rows_in_snapshot: int
    skipped_reason: Optional[str]


__all__ = [
    "CommittedTransaction",
    "CompactionResult",
    "TransactionCommitError",
]
