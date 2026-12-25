"""Whole-table tiered read: the transaction snapshot first, the archive after.

See :mod:`tiered_read` for why the tiers fall through in this order; this
module holds the materializing reader and the error/result types both readers
share.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Literal, NamedTuple

from sqlmodel import Session

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.duckdb import (
    BlobUnavailableError,
    NoLiveTransactionError,
    read_datatable_arrow,
)
from backend.core.tables.storage.archive import DataTableArchiveError
from backend.core.tables.storage.row_scan import arrow_table_to_rows, read_archive
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.models.tables.data_tables import DataTable

logger = logging.getLogger(__name__)


# Caller-facing error message. Same scrubbing posture as
# archive.py — raw exception text from the backend (which can include
# server name / DB name in the diagnostic) stays in logger.exception
# and out of HTTP responses.
_MSG_LIVE_GONE_NO_ARCHIVE = (
    "Live datatable is gone and no parquet archive is available; "
    "the row data has been lost. Restore from a backup."
)


class TieredReadError(Exception):
    """Raised when neither the live table nor an archive can serve
    the read. Distinct from ``DataTableArchiveError`` so endpoint
    code can map this to a 410 Gone (the data once existed and
    no longer does) instead of conflating with backend transient
    failures."""


class TieredReadResult(NamedTuple):
    """Return shape of :func:`read_rows`.

    ``source`` tells the caller (and ultimately the operator UI)
    which tier served the read so a "viewing archived data from
    YYYY-MM-DD" affordance can render. UI without this signal
    has no way to distinguish "current data" from "snapshot
    captured during the archive" — same shape on the wire,
    different operational meaning.

    Source values:

    - ``"transaction"``: served from the latest transaction's
      active files via the Arrow snapshot reader. The default for
      any DataTable that has been materialised under the
      transaction-snapshot model.
    - ``"archive"``: the cold-storage tier.
      Reads the per-table archive blob when no live transaction
      can serve the read.
    """

    rows: list[dict[str, Any]]
    columns: list[str]
    source: Literal["transaction", "archive"]


def read_rows(
    session: Session,
    datatable: DataTable,
    *,
    limit: int | None = None,
    offset: int = 0,
    transaction_id: uuid.UUID | None = None,
    include_internal_columns: bool = False,
    governor: ReadGovernor | None = None,
) -> TieredReadResult:
    """Read the rows the ambient reader may see, under the DataTable's tenant.

    ``governor`` is for copies that must be complete; see
    :meth:`ReadGovernor.for_complete_copy`."""

    with datatable_storage_scope(datatable.tenant_id):
        return _read_rows(
            session,
            datatable,
            limit=limit,
            offset=offset,
            transaction_id=transaction_id,
            include_internal_columns=include_internal_columns,
            governor=governor or ReadGovernor.for_table(session, datatable),
        )


def _read_rows(
    session: Session,
    datatable: DataTable,
    *,
    limit: int | None = None,
    offset: int = 0,
    transaction_id: uuid.UUID | None = None,
    include_internal_columns: bool = False,
    governor: ReadGovernor,
) -> TieredReadResult:
    """Read rows from a DataTable, preferring the transaction's
    Arrow snapshot and falling back to the cold-storage archive.

    ``transaction_id`` lets callers pin the read at a specific
    historical commit (time-travel). When set, the archive
    fall-through is skipped — the archive only holds the live
    state, never historical snapshots, so falling through would
    silently return current data when the caller asked for a past
    point. A bad/missing transaction id surfaces as
    :class:`TieredReadError` instead.

    Resolution order without an explicit transaction:

    1. If ``datatable.live_transaction_id`` is set, read via
       Arrow snapshot loading. This is the default for any DataTable
       materialised under the transaction-snapshot model.
    2. If the transaction tier cannot serve the read (no live
       transaction id, or the live transaction row / blob is
       gone) AND the row carries an ``archived_parquet_key``,
       read from the parquet archive.
    3. If neither tier can serve the read, raise
       :class:`TieredReadError` so the endpoint can return 410.
    """
    # Pinned-transaction path: callers asking for a historical
    # commit get exactly that or an error — no fall-through to
    # tiers that only hold current state.
    if transaction_id is not None:
        try:
            table = read_datatable_arrow(
                session,
                datatable,
                row_cap=limit,
                row_offset=offset,
                transaction_id=transaction_id,
                governor=governor,
            )
            rows, columns = arrow_table_to_rows(
                table,
                include_internal_columns=include_internal_columns,
            )
            return TieredReadResult(rows=rows, columns=columns, source="transaction")
        except (NoLiveTransactionError, BlobUnavailableError) as exc:
            raise TieredReadError(
                f"Transaction {transaction_id} for DataTable {datatable.id} is not retrievable."
            ) from exc

    # Tier 1: transaction Arrow snapshot. Preferred whenever a
    # live transaction exists. We fall through to the archive tier
    # ONLY on errors that mean "this tier can't serve the read at
    # all" (missing transaction row, blob unavailable). Unexpected
    # reader bugs propagate so endpoints do not silently serve stale
    # archive data when the current snapshot path is broken.
    if datatable.live_transaction_id is not None:
        try:
            table = read_datatable_arrow(
                session,
                datatable,
                row_cap=limit,
                row_offset=offset,
                governor=governor,
            )
            rows, columns = arrow_table_to_rows(
                table,
                include_internal_columns=include_internal_columns,
            )
            return TieredReadResult(rows=rows, columns=columns, source="transaction")
        except NoLiveTransactionError:
            # Pointer was non-null but the row isn't there.
            # Genuine inconsistency; fall through to the archive
            # tier rather than 5xx-ing.
            logger.warning(
                "live_transaction_id %s missing for datatable=%s; falling through to archive",
                datatable.live_transaction_id,
                datatable.id,
            )
        except BlobUnavailableError:
            # Object-storage outage / deleted blob / decode
            # failure. Fall through so a transient backend hiccup
            # doesn't break reads on tables that still have an
            # archive blob.
            logger.exception(
                "transaction blob unavailable for datatable=%s; falling through to archive",
                datatable.id,
            )
        # Any other exception propagates so callers see the actual
        # bug instead of silently falling through to stale archive
        # data.

    # Tier 2: cold-storage archive. Reached when there is no live
    # transaction id, or the transaction tier could not serve the
    # read above.
    if not datatable.archived_parquet_key:
        logger.warning(
            "datatable %s has no readable transaction and no archive; row data has been lost",
            datatable.id,
        )
        raise TieredReadError(_MSG_LIVE_GONE_NO_ARCHIVE)
    try:
        rows, columns = read_archive(
            datatable,
            limit,
            governor=governor,
            offset=offset,
            include_internal_columns=include_internal_columns,
        )
    except DataTableArchiveError as archive_exc:
        # The archive itself is broken (missing blob, backend
        # outage). Surface as TieredReadError with a hardcoded
        # message — never embed raw exception text from
        # boto3/pyarrow (would leak bucket / region / endpoint
        # config into HTTP response bodies).
        raise TieredReadError(
            "Live datatable is gone and the parquet archive could not be read; see server logs."
        ) from archive_exc
    logger.info(
        "tiered-read served from archive: id=%s key=%s rows=%d",
        datatable.id,
        datatable.archived_parquet_key,
        len(rows),
    )
    return TieredReadResult(rows=rows, columns=columns, source="archive")


__all__ = ["TieredReadError", "TieredReadResult", "read_rows"]
