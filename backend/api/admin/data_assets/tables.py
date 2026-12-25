"""Admin-gated datatable parquet archive endpoint.

``POST /api/admin/tables/{datatable_id}/archive-to-parquet`` —
snapshots every row of ``datatable_id``'s backing Postgres table
to a parquet blob in the configured object-storage backend and
stamps ``DataTable.archived_parquet_key`` on the row.

Pure write — does NOT drop the live Postgres table. Operators
verify the parquet blob exists, then optionally delete via the
existing ``DELETE /api/tables/{id}`` endpoint. The two-step
flow preserves the verify-before-destroy step and keeps a
combined "archive-and-delete" from encouraging click-and-pray.

Admin-only because cold-storage archival is a compliance
declaration: at the moment of archive the row's value is
captured for institutional record-keeping. Letting any project
member trigger the archive would let an operator rotate keys
out of the live table behind their PI's back.

Every successful archive emits a hash-chained
``datatable.archive`` audit event so the institutional record
can reconstruct who archived which table when (parallel to
the ``hipaa.deidentify`` audit event). The event is emitted BEFORE the
session.commit so audit-write failures can't leave a stamped
row with no compliance trail.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.core.tables.storage.archive import (
    DataTableArchiveError,
    archive_to_parquet,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin", "tables"])


class ArchiveToParquetResponse(BaseModel):
    datatable_id: uuid.UUID
    archived_parquet_key: str
    row_count: int


@router.post(
    "/tables/{datatable_id}/archive-to-parquet",
    response_model=ArchiveToParquetResponse,
    status_code=status.HTTP_201_CREATED,
)
def archive_datatable_to_parquet(
    datatable_id: uuid.UUID,
    request: Request,
    admin: AuthUser = Depends(require_system_admin),
) -> ArchiveToParquetResponse:
    """Snapshot the rows of ``datatable_id`` to a parquet blob.

    Returns the resulting object-storage key + the actual row
    count of the parquet blob (which may diverge from
    ``DataTable.row_count`` if the live table was mutated outside
    the ingestion path).

    400 on tampered ``pg_table_name`` (caller-fixable: the row
    metadata was corrupted, archive can never succeed without
    operator intervention).
    404 on missing DataTable.
    503 on object-storage backend unavailable / put-failure
    (transient — retry).
    """
    with get_session() as session:
        try:
            result = archive_to_parquet(session, datatable_id)
        except DataTableArchiveError as exc:
            message = str(exc)
            # Map error categories to HTTP shapes. Generic helper-
            # facing messages are safe to forward as the HTTP
            # detail; the helper deliberately does NOT embed
            # raw exception text from pyarrow / boto3 (that
            # would leak bucket / endpoint / region into the
            # response body).
            if "not found" in message:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=message,
                ) from exc
            if "allowlist" in message:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=message,
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=message,
            ) from exc

        # Audit BEFORE commit — if audit insert fails (chain
        # contention, malformed details), the archive's stamp on
        # the DataTable row stays uncommitted so the institution
        # never carries an archived-blob row with no compliance
        # trail. record_event itself is fail-open (per its
        # docstring) — it never raises — so this is layered
        # defense, not a single point of failure.
        record_event(
            session=session,
            event_type="datatable.archive",
            actor=admin,
            target_type="datatable",
            target_id=str(datatable_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "archived_parquet_key": result.key,
                "row_count": result.row_count,
            },
        )

        session.commit()
        logger.info(
            "Admin %s archived datatable %s to %s (%d rows)",
            admin.user_id,
            datatable_id,
            result.key,
            result.row_count,
        )
        return ArchiveToParquetResponse(
            datatable_id=datatable_id,
            archived_parquet_key=result.key,
            row_count=result.row_count,
        )
