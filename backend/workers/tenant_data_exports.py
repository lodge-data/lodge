"""Worker that builds one organization's data export archive.

The shared lifecycle's shape: claim, commit, work under a timer-renewed lease,
terminalize fenced. The archive is written to local scratch space, scanned for
sensitive data as it is written, uploaded under the organization's storage
scope, and only then published on the run row. An archive that is not
published is deleted before the worker lets go of the run.
"""

from __future__ import annotations

import io
import logging
import tempfile
import uuid
from typing import TYPE_CHECKING, Any

import dramatiq

from backend.modules.tenants.data_export_run_kind import TENANT_DATA_EXPORT_RUN_KIND

if TYPE_CHECKING:
    from backend.core.runtime import RunLeaseHandle
    from backend.modules.tenants.data_export_archive import ArchiveSummary

logger = logging.getLogger(__name__)

FAILED_GENERIC = (
    "The export could not be completed. Start a new export, and contact support if it fails again."
)
FAILED_DLP = (
    "The export was stopped because your organization's data loss prevention policy found "
    "sensitive data in it. An administrator can review the findings in the audit log."
)
FAILED_STORAGE = (
    "The export could not be stored because this deployment's storage is full. Contact "
    "support to free space, then start a new export."
)
FAILED_DEADLINE = "The export took longer than 24 hours and was stopped. Start a new export."


def archive_prefix(run_id: uuid.UUID) -> str:
    """Where one run's archive objects live inside the organization's storage."""

    return f"data-exports/{run_id}/"


@dramatiq.actor(
    queue_name="background",
    max_retries=0,
    time_limit=TENANT_DATA_EXPORT_RUN_KIND.actor_time_limit_ms(),
    notify_shutdown=True,
)
def run_tenant_data_export(run_id: str, lease_token: str | None = None) -> None:
    """Build one organization data export outside the request."""

    try:
        parsed_run_id = uuid.UUID(run_id)
        parsed_lease = uuid.UUID(lease_token) if lease_token else None
    except ValueError:
        logger.warning("Invalid organization export run_id=%r", run_id)
        return

    import backend.workers.runtime as runtime
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.ontology.branch_scope import selected_branch_scope

    runtime.refresh_settings_overrides()
    # An export belongs to the organization across every branch, and it reads
    # with the system role, so neither the enqueueing request's branch nor its
    # tenant is inherited. The organization is bound from the run row below.
    with selected_branch_scope(None), tenant_scope(None):
        _run_claimed_export(parsed_run_id, parsed_lease)


def _run_claimed_export(run_id: uuid.UUID, lease_token: uuid.UUID | None) -> None:
    import backend.workers.runtime as runtime
    from backend.core.runtime import Refused, RunCancellationRequested, run_lease
    from backend.core.runtime.actor import guard_run
    from backend.models.tenants.data_exports import TenantDataExport
    from backend.modules.tenants.data_export_runs import (
        REQUESTER_NOT_ADMINISTRATOR,
        cancel_data_export,
        claim_data_export,
        fail_data_export,
        requester_is_administrator,
        start_data_export,
    )

    with runtime.get_session() as session:
        claim = claim_data_export(session, run_id=run_id)
        if isinstance(claim, Refused):
            session.commit()
            logger.info("organization export %s not claimed: %s", run_id, claim.reason)
            return
        token = claim.lease_token
        run = session.get(TenantDataExport, run_id)
        assert run is not None  # claimed above
        tenant_id, requested_by = run.tenant_id, run.requested_by
        # An administrator removed after asking must not still receive every
        # record in the organization.
        if not requester_is_administrator(session, tenant_id=tenant_id, user_id=requested_by):
            fail_data_export(
                session, run_id=run_id, lease_token=token, message=REQUESTER_NOT_ADMINISTRATOR
            )
            session.commit()
            return
        start_data_export(session, run_id=run_id, lease_token=token)
        session.commit()

    def work() -> None:
        with run_lease(TENANT_DATA_EXPORT_RUN_KIND, run_id, lease_token=token) as lease:
            build_and_publish(run_id=run_id, tenant_id=tenant_id, lease=lease, lease_token=token)

    def on_cancelled(exc: BaseException) -> None:
        with runtime.get_session() as session:
            cancel_data_export(session, run_id=run_id, lease_token=token)
            session.commit()

    guard_run(
        run_id=run_id,
        lease_token=token,
        label="organization data export",
        work=work,
        record_failure=_record_failure,
        cancelled_exception=RunCancellationRequested,
        on_cancelled=on_cancelled,
        failure_message=failure_reason,
    )


def build_and_publish(
    *,
    run_id: uuid.UUID,
    tenant_id: uuid.UUID,
    lease: RunLeaseHandle,
    lease_token: uuid.UUID,
) -> None:
    """Write, scan, upload and publish the archive for one claimed run."""

    import backend.workers.runtime as runtime
    from backend.config import settings
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.runtime import bounded_session
    from backend.core.runtime.sessions import progress_session
    from backend.modules.object_storage import get_object_storage
    from backend.modules.object_storage.allowance_exemption import tenant_allowance_exempt
    from backend.modules.object_storage.streaming import CheckedFile, verify_upload
    from backend.modules.tenants.data_export_archive import build_archive
    from backend.modules.tenants.data_export_runs import (
        complete_data_export,
        record_data_export_progress,
    )

    def progress(stage: str, done: int, total: int) -> None:
        lease.check()
        record_data_export_progress(
            run_id=run_id,
            lease_token=lease_token,
            stage=stage,
            done=done,
            total=total,
            # The reserved progress pool: a table's read holds a worker-pool
            # connection while it streams, so progress must not queue behind it.
            session_factory=progress_session,
        )

    def session_factory() -> Any:
        return bounded_session(TENANT_DATA_EXPORT_RUN_KIND, session_factory=runtime.get_session)

    key = f"{archive_prefix(run_id)}{lease_token}.zip"
    published = False
    dlp_enabled = bool(settings.dlp_scan_enabled)
    with tenant_scope(tenant_id):
        storage = get_object_storage()
        try:
            # A worker that died after uploading left an object nobody can
            # download; it is reclaimed before this attempt writes its own.
            for previous in list(storage.list(archive_prefix(run_id))):
                lease.check()
                storage.delete(previous)
            with tempfile.TemporaryFile("w+b") as payload:
                summary = build_archive(
                    tenant_id=tenant_id,
                    payload=payload,
                    session_factory=session_factory,
                    checkpoint=lease.check,
                    progress=progress,
                    dlp_enabled=dlp_enabled,
                )
                _record_dlp(run_id=run_id, summary=summary, enabled=dlp_enabled)
                progress("Uploading the archive", summary.work_units, summary.work_units)
                size = payload.tell()
                payload.seek(0)
                # The organization owns this data even when its storage
                # allowance is used up, so the archive alone is admitted past
                # that allowance (the deployment's own capacity still applies).
                with (
                    io.BufferedReader(CheckedFile(payload, lease.check)) as stream,
                    tenant_allowance_exempt(),
                ):
                    stored = storage.put(key, stream, content_type="application/zip")
                verify_upload(storage, key, stored, size)
            lease.prepare_terminalization()
            with runtime.get_session() as session:
                complete_data_export(
                    session,
                    tenant_id=tenant_id,
                    run_id=run_id,
                    lease_token=lease_token,
                    archive_key=key,
                    archive_bytes=size,
                    summary=summary,
                )
                session.commit()
            published = True
        finally:
            if not published:
                _delete_unpublished(storage, key)


def _record_dlp(*, run_id: uuid.UUID, summary: ArchiveSummary, enabled: bool) -> None:
    """Audit the scan on its own committed session, then apply block mode.

    Committed before block mode raises, so a stopped export still leaves the
    record of why it stopped.
    """

    import backend.workers.runtime as runtime
    from backend.modules.compliance.dlp import (
        SURFACE_ORGANIZATION_EXPORT,
        enforce_dlp_result,
        record_dlp_scan_disabled,
    )

    with runtime.get_session() as audit:
        try:
            if enabled:
                enforce_dlp_result(
                    summary.dlp,
                    surface=SURFACE_ORGANIZATION_EXPORT,
                    target_id=str(run_id),
                    session=audit,
                )
            else:
                record_dlp_scan_disabled(
                    surface=SURFACE_ORGANIZATION_EXPORT, target_id=str(run_id), session=audit
                )
        finally:
            audit.commit()


def _delete_unpublished(storage: Any, key: str) -> None:
    """Remove an archive that was never published; the run is ending anyway."""

    from backend.modules.object_storage import ObjectNotFoundError

    try:
        storage.delete(key)
    except ObjectNotFoundError:
        return
    except Exception:  # noqa: BLE001 - the expiry sweep reclaims the prefix
        logger.exception("organization export could not delete unpublished archive %s", key)


def failure_reason(exc: Exception) -> str:
    """The reason an administrator reads, never a storage or driver message."""

    from backend.core.runtime import RunDeadlineExceeded
    from backend.modules.compliance.dlp import DlpBlockedError
    from backend.modules.object_storage.quota import StorageQuotaExceededError

    if isinstance(exc, DlpBlockedError):
        return FAILED_DLP
    if isinstance(exc, StorageQuotaExceededError):
        return FAILED_STORAGE
    if isinstance(exc, RunDeadlineExceeded):
        return FAILED_DEADLINE
    return FAILED_GENERIC


def _record_failure(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str | None = None,
) -> None:
    """Record why this run ended, on a session of its own."""

    import backend.workers.runtime as runtime
    from backend.core.runtime import FAILURE_ERROR, RunLeaseLost
    from backend.modules.tenants.data_export_runs import fail_data_export

    try:
        with runtime.get_session() as session:
            fail_data_export(
                session,
                run_id=run_id,
                lease_token=lease_token,
                message=message,
                failure_kind=failure_kind or FAILURE_ERROR,
            )
            session.commit()
    except RunLeaseLost:
        logger.warning("organization export %s could not record its failure: lease moved", run_id)
    except Exception:  # noqa: BLE001
        logger.exception("organization export %s could not record terminal state", run_id)


__all__ = [
    "FAILED_DLP",
    "FAILED_GENERIC",
    "archive_prefix",
    "build_and_publish",
    "failure_reason",
    "run_tenant_data_export",
]
