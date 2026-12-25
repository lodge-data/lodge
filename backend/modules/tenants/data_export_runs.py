"""Durable lifecycle for self-serve organization data exports.

Admission (one live export per organization), the worker's claim, progress
that also carries cancellation, fenced terminal state, the administrator's
cancel, and the read shape the admin page lists.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Callable

from sqlalchemy import text, update
from sqlmodel import Session, col, select

from backend.core.runtime import (
    FAILURE_ERROR,
    ClaimResult,
    cancel_run,
    claim_run,
    complete_run,
    fail_run,
    refuse_claim,
    report_progress,
)
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.tenants.data_exports import (
    TENANT_DATA_EXPORT_STATUSES,
    TenantDataExport,
    TenantDataExportRead,
)
from backend.modules.tenants.data_export_run_kind import TENANT_DATA_EXPORT_RUN_KIND

if TYPE_CHECKING:
    from backend.modules.tenants.data_export_archive import ArchiveSummary

ACTIVE_STATUSES = TENANT_DATA_EXPORT_STATUSES.active
CLAIMED_STATUSES = TENANT_DATA_EXPORT_STATUSES.claimed

#: How long a finished archive stays downloadable before it is deleted.
EXPORT_RETENTION = timedelta(days=7)

#: The capability that admits an export. It is the reserved administrator
#: capability: an export reads every record in the organization, and the
#: narrower tenant grants must not be a path to that.
EXPORT_CAPABILITY = "tenant.administer"

REQUESTER_NOT_ADMINISTRATOR = (
    "The administrator who requested this export no longer has administrator access."
)


def _lock_tenant_export(session: Session, tenant_id: uuid.UUID) -> None:
    """The transaction-scoped lock that admits one export per organization."""

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"tenant-data-export:{tenant_id}"},
    )


def enqueue_data_export(
    session: Session, *, tenant_id: uuid.UUID, actor_id: uuid.UUID
) -> tuple[TenantDataExport, bool]:
    """Create the organization's export, or return the one already running.

    Returns the run and whether this call created it, so a caller offers a new
    run to the worker exactly once.
    """

    _lock_tenant_export(session, tenant_id)
    existing = session.exec(
        select(TenantDataExport)
        .where(
            col(TenantDataExport.tenant_id) == tenant_id,
            col(TenantDataExport.status).in_(ACTIVE_STATUSES),
        )
        .order_by(col(TenantDataExport.created_at).desc())
        .limit(1)
    ).first()
    if existing is not None:
        return existing, False
    now = utcnow()
    run = TenantDataExport(
        tenant_id=tenant_id,
        requested_by=actor_id,
        status="queued",
        stage="queued",
        deadline_at=TENANT_DATA_EXPORT_RUN_KIND.deadline_from(now),
        last_dispatched_at=now,
        dispatch_expires_at=now + TENANT_DATA_EXPORT_RUN_KIND.dispatch_ttl,
        dispatch_count=1,
    )
    session.add(run)
    session.flush()
    return run, True


#: How many past exports the admin page lists. Expired rows are kept for the
#: audit trail; the page shows the most recent ones.
LISTED_EXPORTS = 50


def list_data_exports(session: Session, *, tenant_id: uuid.UUID) -> list[TenantDataExport]:
    """The organization's most recent exports, newest first."""

    return list(
        session.exec(
            select(TenantDataExport)
            .where(col(TenantDataExport.tenant_id) == tenant_id)
            .order_by(col(TenantDataExport.created_at).desc())
            .limit(LISTED_EXPORTS)
        ).all()
    )


def tenant_data_export(
    session: Session, *, tenant_id: uuid.UUID, export_id: uuid.UUID
) -> TenantDataExport | None:
    """One export, only when it belongs to ``tenant_id``."""

    return session.exec(
        select(TenantDataExport).where(
            col(TenantDataExport.id) == export_id,
            col(TenantDataExport.tenant_id) == tenant_id,
        )
    ).first()


def is_downloadable(run: TenantDataExport, now: datetime | None = None) -> bool:
    return (
        run.status == "completed"
        and run.archive_key is not None
        and run.expires_at is not None
        and run.expires_at > (now or utcnow())
    )


def data_export_read(run: TenantDataExport) -> TenantDataExportRead:
    read = TenantDataExportRead.model_validate(run, from_attributes=True)
    object.__setattr__(read, "downloadable", is_downloadable(run))
    return read


def requester_is_administrator(
    session: Session, *, tenant_id: uuid.UUID, user_id: uuid.UUID | None
) -> bool:
    """Whether ``user_id`` is still an active administrator of ``tenant_id``.

    Re-read when the worker starts and before every download, so revoking an
    administrator stops an export they requested from running or being fetched.
    """

    from backend.modules.permissions.tenant_roles import resolve_tenant_capabilities

    if user_id is None:
        return False
    user = session.get(User, user_id)
    if user is None or not user.is_active or user.tenant_id != tenant_id:
        return False
    if user.is_admin:
        return True
    return EXPORT_CAPABILITY in resolve_tenant_capabilities(
        session, tenant_id=tenant_id, user_id=user_id
    )


def claim_data_export(session: Session, *, run_id: uuid.UUID) -> ClaimResult:
    """Take ownership of an export, or say why this worker cannot. Caller commits."""

    run = session.get(TenantDataExport, run_id)
    if run is None:
        return refuse_claim(
            session, TENANT_DATA_EXPORT_RUN_KIND, run_id, "the export record no longer exists"
        )
    return claim_run(session, TENANT_DATA_EXPORT_RUN_KIND, run_id)


def start_data_export(session: Session, *, run_id: uuid.UUID, lease_token: uuid.UUID) -> None:
    session.execute(
        update(TenantDataExport)
        .where(col(TenantDataExport.id) == run_id)
        .where(col(TenantDataExport.lease_token) == lease_token)
        .values(stage="Planning the export", started_at=utcnow()),
        execution_options={"synchronize_session": False},
    )


def record_data_export_progress(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    stage: str,
    done: int,
    total: int,
    session_factory: Callable[[], object],
) -> None:
    """Publish progress from a side transaction; raise when cancelled or fenced out."""

    report_progress(
        TENANT_DATA_EXPORT_RUN_KIND,
        run_id,
        lease_token=lease_token,
        done=done,
        total=total,
        stage=stage[:128],
        session_factory=session_factory,  # type: ignore[arg-type]
        cancel_requested_field="cancel_requested_at",
    )


def complete_data_export(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    archive_key: str,
    archive_bytes: int,
    summary: ArchiveSummary,
) -> None:
    """Publish the finished archive and retire the organization's earlier ones.

    Archives are admitted past the organization's storage allowance, so only
    the newest finished one is kept: earlier archives expire now and the expiry
    sweep deletes them. Repeated exports therefore never accumulate storage.
    """

    now = utcnow()
    complete_run(
        session,
        TENANT_DATA_EXPORT_RUN_KIND,
        run_id,
        lease_token=lease_token,
        status="completed",
        values={
            "stage": "Ready to download",
            "archive_key": archive_key,
            "archive_bytes": archive_bytes,
            "table_count": summary.table_count,
            "row_count": summary.row_count,
            "file_count": summary.file_count,
            "unreadable_count": summary.unreadable_count,
            "expires_at": now + EXPORT_RETENTION,
            "work_units_done": summary.work_units,
            "work_units_total": summary.work_units,
        },
    )
    session.execute(
        update(TenantDataExport)
        .where(
            col(TenantDataExport.tenant_id) == tenant_id,
            col(TenantDataExport.id) != run_id,
            col(TenantDataExport.status) == "completed",
            col(TenantDataExport.expired_at).is_(None),
            col(TenantDataExport.expires_at) > now,
        )
        .values(expires_at=now)
    )


def fail_data_export(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str = FAILURE_ERROR,
) -> None:
    fail_run(
        session,
        TENANT_DATA_EXPORT_RUN_KIND,
        run_id,
        lease_token=lease_token,
        error=message,
        failure_kind=failure_kind,
        values={"stage": "Failed"},
    )


def cancel_data_export(session: Session, *, run_id: uuid.UUID, lease_token: uuid.UUID) -> None:
    cancel_run(
        session,
        TENANT_DATA_EXPORT_RUN_KIND,
        run_id,
        lease_token=lease_token,
        status="cancelled",
        values={"stage": "Cancelled"},
    )


def request_data_export_cancellation(
    session: Session, *, run: TenantDataExport, actor_id: uuid.UUID
) -> TenantDataExport:
    """Ask a running export to stop; end a queued one outright.

    Conditional statements rather than ORM assignments: the caller's instance
    may predate the worker's fenced claim, and terminalizing a claimed run on
    that stale reading would publish ``cancelled`` while its worker still runs.
    """

    now = utcnow()
    session.execute(
        update(TenantDataExport)
        .where(col(TenantDataExport.id) == run.id)
        .where(col(TenantDataExport.status).in_(ACTIVE_STATUSES))
        .where(col(TenantDataExport.cancel_requested_at).is_(None))
        .values(cancel_requested_at=now, cancel_requested_by=actor_id),
        execution_options={"synchronize_session": False},
    )
    session.execute(
        update(TenantDataExport)
        .where(col(TenantDataExport.id) == run.id)
        .where(col(TenantDataExport.status).in_(TENANT_DATA_EXPORT_STATUSES.queued))
        .where(col(TenantDataExport.lease_token).is_(None))
        .values(status="cancelled", stage="Cancelled", completed_at=now, lease_expires_at=None),
        execution_options={"synchronize_session": False},
    )
    session.flush()
    session.refresh(run)
    return run


def finalize_stale_data_export_cancellations(session: Session) -> int:
    """End cancelled exports whose worker died before it noticed the request.

    The shared recovery sweep never re-dispatches a run with a pending
    cancellation, which also means nothing ends it: the row would keep the
    organization's single export slot until its deadline. Bounded by
    ``reclaim_grace`` so a live worker is never terminalized under itself.
    """

    now = utcnow()
    lease_expires = col(TenantDataExport.lease_expires_at)
    result = session.execute(
        update(TenantDataExport)
        .where(col(TenantDataExport.status).in_(CLAIMED_STATUSES))
        .where(col(TenantDataExport.cancel_requested_at).is_not(None))
        .where(
            lease_expires.is_(None)
            | (lease_expires < now - TENANT_DATA_EXPORT_RUN_KIND.reclaim_grace)
        )
        .values(
            status="cancelled",
            stage="Cancelled",
            completed_at=now,
            lease_token=None,
            lease_expires_at=None,
            blocked_reason=None,
        ),
        execution_options={"synchronize_session": False},
    )
    session.flush()
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


__all__ = [
    "EXPORT_CAPABILITY",
    "EXPORT_RETENTION",
    "REQUESTER_NOT_ADMINISTRATOR",
    "cancel_data_export",
    "claim_data_export",
    "complete_data_export",
    "data_export_read",
    "enqueue_data_export",
    "fail_data_export",
    "finalize_stale_data_export_cancellations",
    "is_downloadable",
    "list_data_exports",
    "record_data_export_progress",
    "request_data_export_cancellation",
    "requester_is_administrator",
    "start_data_export",
    "tenant_data_export",
]
