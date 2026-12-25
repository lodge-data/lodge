"""Public package surface for DataTable transaction operations."""

from __future__ import annotations

from backend.core.tables.transactions.commits import commit_append, commit_snapshot
from backend.core.tables.transactions.compaction import (
    DEFAULT_COMPACT_DELETE_RATIO_THRESHOLD,
    DEFAULT_COMPACT_FILE_COUNT_THRESHOLD,
    compact_datatable,
    should_compact,
)
from backend.core.tables.transactions.reads import read_transaction_rows
from backend.core.tables.transactions.types import (
    CommittedTransaction,
    CompactionResult,
    TransactionCommitError,
)
from backend.core.tables.transactions.upserts import commit_upsert

__all__ = [
    "CommittedTransaction",
    "CompactionResult",
    "DEFAULT_COMPACT_DELETE_RATIO_THRESHOLD",
    "DEFAULT_COMPACT_FILE_COUNT_THRESHOLD",
    "TransactionCommitError",
    "commit_append",
    "commit_snapshot",
    "commit_upsert",
    "compact_datatable",
    "read_transaction_rows",
    "should_compact",
]
