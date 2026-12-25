"""Fenced, resumable whole-object safety checks and encrypted Blob persistence."""

from __future__ import annotations

import io
import logging
import time
import uuid
from typing import BinaryIO, cast

import dramatiq

from backend.config import settings
from backend.core.files import create_verified_stream_file_asset, file_blob_key
from backend.core.files.staged_uploads import StagedPartsReader, staged_part_keys
from backend.core.middleware.library_context import DeferredDestination, deferred_destination_scope
from backend.core.ontology.branch_scope import selected_branch_scope, visible_scoped_row_or_none
from backend.core.ops.drain_lease import hold_drain_lease
from backend.core.runtime import (
    Claimed,
    RunCancellationRequested,
    RunDeadlineExceeded,
    RunLeaseLost,
    cancel_run,
    claim_run,
    complete_run,
    fail_run,
    interruption_handoff_recorder,
    lock_run_for_commit,
    report_progress,
    run_lease,
)
from backend.core.runtime.actor import guard_run
from backend.core.runtime.defer import defer_run, requeue_attempt
from backend.core.runtime.sessions import progress_session
from backend.core.runtime.transient import failure_record, is_transient_failure
from backend.core.security import azure_malware
from backend.core.security.malware import MAX_SCAN_BYTES, MalwareScanError
from backend.models.base import utcnow
from backend.models.file_upload_sessions import FileUploadSession
from backend.modules.files.upload_authority import authorize_upload
from backend.modules.files.upload_run_kind import UPLOAD_RUN_KIND as KIND
from backend.modules.library.destinations import capture_request_destination
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.object_storage.cleanup import purge_blob_keys
from backend.modules.ontology.entity_evidence import DIRECT_UPLOAD_SOURCE
from backend.workers.runtime import get_session

logger = logging.getLogger(__name__)

#: Outcomes another attempt cannot change, even when a timeout led to them.
FINAL_FAILURES = (
    RunCancellationRequested,
    RunDeadlineExceeded,
    RunLeaseLost,
    azure_malware.ScanCancelled,
    MalwareScanError,
)


def _upload(session, identifier) -> FileUploadSession:
    row = visible_scoped_row_or_none(session, FileUploadSession, identifier)
    if row is None:
        raise PermissionError("Upload session is no longer available")
    return row


def _release_parts(upload) -> None:
    with project_storage_scope(upload.tenant_id, upload.project_id):
        purge_blob_keys(
            staged_part_keys(
                project_id=upload.project_id,
                session_id=upload.id,
                count=upload.received_chunks,
            )
        )


def _file_commit_visible(identifier: uuid.UUID, file_id: uuid.UUID, key: str) -> bool:
    """Resolve an ambiguous commit before deleting the bytes it may have published."""
    with get_session() as session:
        upload = _upload(session, identifier)
        return (
            upload.status == "completed"
            and upload.file_id == file_id
            and key == file_blob_key(project_id=upload.project_id, file_id=file_id)
        )


def execute_upload(identifier: uuid.UUID) -> bool:
    """Return True when a later poll is needed; no worker waits for a cloud scan."""
    with get_session() as session:
        claim = claim_run(session, KIND, identifier)
        session.commit()
    if not isinstance(claim, Claimed):
        return False
    deferred = False
    active_pending = None
    progress_offset = 0
    upload_size = 0
    with run_lease(KIND, identifier, lease_token=claim.lease_token) as lease:
        last_report = 0.0
        last_stage = None

        def checkpoint(stage, count, proof):
            nonlocal last_report, last_stage
            lease.check()
            now = time.monotonic()
            if now - last_report < 1 and stage == last_stage:
                return
            report_progress(
                KIND,
                identifier,
                lease_token=claim.lease_token,
                done=progress_offset + count,
                total=progress_offset + 2 * upload_size,
                stage={
                    "transferring_to_scanner": "Preparing complete file for safety check",
                    "waiting_for_scan": "Waiting for file safety result",
                    "saving": "Encrypting and saving checked file",
                }.get(stage, stage),
                session_factory=progress_session,
                cancel_requested_field="cancel_requested_at",
            )
            last_report = now
            last_stage = stage

        def cancelled():
            lease.check()
            return False

        def work():
            nonlocal deferred, active_pending, progress_offset, upload_size
            with get_session() as session:
                upload = _upload(session, identifier)
                authorize_upload(session, upload)
                if upload.cancel_requested_at is not None:
                    raise RunCancellationRequested("Upload cancelled")
                details = dict(upload.finalization_context or {})
                upload_size = upload.size_bytes
                completed_stage = upload_size if details.get("pending_scan") else 0
                # Keep the shared work clock monotonic when an unfinished
                # transfer restarts. A saved scanner object is reusable work.
                progress_offset = max(0, upload.work_units_done - completed_stage)
                details["progress_offset"] = progress_offset
            report_progress(
                KIND,
                identifier,
                lease_token=claim.lease_token,
                done=upload.work_units_done,
                total=progress_offset + 2 * upload_size,
                values={"finalization_context": details},
                session_factory=progress_session,
                cancel_requested_field="cancel_requested_at",
            )
            storage = get_object_storage()
            receipt = None
            pending = None
            if settings.malware_scan_required and upload.size_bytes > MAX_SCAN_BYTES:
                if settings.malware_large_file_backend != "azure_defender":
                    raise MalwareScanError("Large-file scanning is not configured")
                if details.get("pending_scan"):
                    pending = azure_malware.PendingScan(**details["pending_scan"])
                    receipt = azure_malware.check_scan(pending)
                else:
                    with project_storage_scope(upload.tenant_id, upload.project_id):
                        source = StagedPartsReader(
                            storage,
                            staged_part_keys(
                                project_id=upload.project_id,
                                session_id=upload.id,
                                count=upload.received_chunks,
                            ),
                        )
                        pending = azure_malware.start_scan(
                            cast(BinaryIO, source),
                            upload.size_bytes,
                            progress=checkpoint,
                            cancelled=cancelled,
                        )
                    details["pending_scan"] = pending.as_payload()
                active_pending = pending
                if receipt is None:
                    lease.prepare_terminalization()
                    with get_session() as session:
                        lock_run_for_commit(session, KIND, identifier, claim.lease_token)
                        current = _upload(session, identifier)
                        if current.cancel_requested_at is not None:
                            raise RunCancellationRequested("Upload cancelled")
                        defer_run(
                            session,
                            KIND,
                            identifier,
                            lease_token=claim.lease_token,
                            values={
                                "phase": "Waiting for file safety result",
                                "finalization_context": details,
                                "work_units_done": progress_offset + upload.size_bytes,
                            },
                        )
                        session.commit()
                    deferred = True
                    return

            destination = DeferredDestination.from_payload(details.get("destination"))

            def save(source):
                base = upload.size_bytes if pending else 0
                checkpoint("saving", base, {})
                produced_key = None
                produced_file_id = None
                commit_started = False

                class SavingSource(io.RawIOBase):
                    count = 0

                    def readable(self):
                        return True

                    def read(self, size=-1):
                        lease.check()
                        data = source.read(8 * 1024 * 1024 if size < 0 else size)
                        self.count += len(data)
                        checkpoint("saving", base + self.count, {})
                        return data

                    def seekable(self):
                        return source.seekable()

                    def tell(self):
                        return source.tell()

                    def seek(self, offset, whence=0):
                        return source.seek(offset, whence)

                try:
                    with get_session() as session:
                        current = _upload(session, identifier)
                        authorize_upload(session, current)
                        with deferred_destination_scope(destination):
                            file = create_verified_stream_file_asset(
                                session,
                                project_id=upload.project_id,
                                tenant_id=upload.tenant_id,
                                created_by=upload.created_by,
                                source=SavingSource(),
                                size_bytes=upload.size_bytes,
                                content_hash=pending.sha256 if pending else None,
                                filename=upload.filename,
                                content_type=upload.content_type,
                                metadata={
                                    "source": DIRECT_UPLOAD_SOURCE,
                                    "upload_session_id": str(identifier),
                                    "scan": {
                                        **pending.as_payload(),
                                        "provider": "azure_defender",
                                        "result": "clean",
                                        "checked_at": receipt.checked_at,
                                    }
                                    if pending and receipt
                                    else {},
                                },
                                object_storage=storage,
                                clean_scan=receipt,
                                release_transaction_during_stream=True,
                            )
                        produced_key = file.blob_key
                        produced_file_id = file.id
                        lease.check()
                        lock_run_for_commit(session, KIND, identifier, claim.lease_token)
                        session.expire_all()
                        current = _upload(session, identifier)
                        user = authorize_upload(session, current)
                        # Placement is a deferred database trigger, so retain
                        # the captured destination until the commit executes it.
                        with deferred_destination_scope(destination):
                            capture_request_destination(session, upload.project_id, user)
                            if current.cancel_requested_at is not None:
                                raise RunCancellationRequested("Upload cancelled")
                            lease.prepare_terminalization()
                            complete_run(
                                session,
                                KIND,
                                identifier,
                                lease_token=claim.lease_token,
                                status="completed",
                                values={
                                    "file_id": file.id,
                                    "phase": "File ready",
                                    "work_units_done": progress_offset + 2 * upload.size_bytes,
                                    "work_units_total": progress_offset + 2 * upload.size_bytes,
                                    "finalization_context": {
                                        **details,
                                        "completed_file": {
                                            "id": str(file.id),
                                            "name": file.name,
                                            "filename": file.filename,
                                            "content_type": file.content_type,
                                            "size_bytes": file.size_bytes,
                                            "project_id": str(file.project_id),
                                            "extra_metadata": file.extra_metadata,
                                            "has_blob": bool(file.blob_key),
                                        },
                                    },
                                },
                            )
                            commit_started = True
                            session.commit()
                except BaseException as error:
                    if produced_key:
                        if commit_started:
                            assert produced_file_id is not None
                            try:
                                committed = _file_commit_visible(
                                    identifier, produced_file_id, produced_key
                                )
                            except Exception as verification_error:
                                logger.exception(
                                    "Could not verify upload %s commit; preserving its Blob",
                                    identifier,
                                )
                                raise error from verification_error
                            if committed:
                                if isinstance(error, Exception):
                                    logger.warning(
                                        "Upload %s committed despite a connection error", identifier
                                    )
                                    return
                                raise
                        with project_storage_scope(upload.tenant_id, upload.project_id):
                            storage.delete(produced_key)
                    raise

            if receipt:
                with azure_malware.scanned_source(receipt) as source:
                    save(source)
            else:
                with project_storage_scope(upload.tenant_id, upload.project_id):
                    save(
                        StagedPartsReader(
                            storage,
                            staged_part_keys(
                                project_id=upload.project_id,
                                session_id=upload.id,
                                count=upload.received_chunks,
                            ),
                        )
                    )
            # The file is already committed and usable. Cleanup must not try
            # to terminalize its now-released run lease on a storage outage.
            try:
                if receipt:
                    azure_malware.delete_scan(receipt.pending)
                _release_parts(upload)
            except Exception:
                logger.warning(
                    "Upload %s temporary Blob cleanup deferred to retention",
                    identifier,
                    exc_info=True,
                )

        last_failure = None

        def queue_retry(record: dict) -> bool:
            """Hand a connection-level failure back to the queue, fenced and capped."""
            lease.prepare_terminalization()
            with get_session() as session:
                lock_run_for_commit(session, KIND, identifier, claim.lease_token)
                current = _upload(session, identifier)
                if current.cancel_requested_at is not None:
                    raise RunCancellationRequested("Upload cancelled")
                if current.attempt_count >= KIND.max_attempts or (
                    current.deadline_at is not None and current.deadline_at <= utcnow()
                ):
                    return False
                context = dict(current.finalization_context or {})
                if active_pending:
                    # A finished scanner copy outlives this attempt: the retry
                    # polls its verdict instead of copying the file again.
                    context["pending_scan"] = active_pending.as_payload()
                context["transient_retries"] = [
                    *context.get("transient_retries", []),
                    {**record, "attempt": current.attempt_count},
                ]
                requeue_attempt(
                    session,
                    KIND,
                    identifier,
                    lease_token=claim.lease_token,
                    values={
                        "phase": "Retrying after a connection problem",
                        "finalization_context": context,
                    },
                )
                session.commit()
            return True

        def attempt():
            nonlocal deferred, last_failure
            try:
                work()
            except Exception as error:
                record = failure_record(error)
                if is_transient_failure(error, final=FINAL_FAILURES) and queue_retry(record):
                    logger.warning(
                        "Upload %s hit a connection problem; retry queued",
                        identifier,
                        exc_info=error,
                    )
                    deferred = True
                    return
                last_failure = record
                raise

        def finish(*, message, status, **kwargs):
            lease.prepare_terminalization()
            with get_session() as session:
                upload = _upload(session, identifier)
                details = dict(upload.finalization_context or {})
                if status == "aborted":
                    cancel_run(
                        session,
                        KIND,
                        identifier,
                        lease_token=claim.lease_token,
                        status=status,
                        values={"phase": "Upload cancelled"},
                    )
                else:
                    fail_run(
                        session,
                        KIND,
                        identifier,
                        lease_token=claim.lease_token,
                        error=message,
                        failure_kind=kwargs.get("failure_kind") or "error",
                        values={
                            "phase": "File needs attention",
                            "finalization_context": {**details, "last_failure": last_failure},
                        },
                    )
                session.commit()
            pending = active_pending or (
                azure_malware.PendingScan(**details["pending_scan"])
                if details.get("pending_scan")
                else None
            )
            if pending:
                azure_malware.delete_scan(pending)
            if status == "aborted":
                _release_parts(upload)

        guard_run(
            run_id=identifier,
            lease_token=claim.lease_token,
            label="file upload",
            work=attempt,
            record_failure=lambda **kw: finish(status="failed", **kw),
            record_interruption=interruption_handoff_recorder(
                get_session, KIND, label="file upload"
            ),
            cancelled_exception=RunCancellationRequested,
            on_cancelled=lambda exc: finish(status="aborted", message=str(exc)),
            failure_message=lambda exc: (
                str(exc)
                if isinstance(exc, (MalwareScanError, PermissionError))
                else f"File could not be checked or saved ({type(exc).__name__}). "
                "Retry the upload session."
            ),
        )
    return deferred


@dramatiq.actor(queue_name="connectors", max_retries=0, time_limit=18_000_000, notify_shutdown=True)
def finalize_file_upload(session_id: str, project_branch_id: str | None = None) -> None:
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.workers import runtime

    runtime.refresh_settings_overrides()
    with (
        selected_branch_scope(resolve_project_branch_argument(project_branch_id)),
        hold_drain_lease(
            "file-upload",
            label=f"upload={session_id}",
            max_seconds=KIND.max_duration.total_seconds(),
        ),
    ):
        if execute_upload(uuid.UUID(session_id)):
            finalize_file_upload.send_with_options(
                args=(session_id, project_branch_id), delay=30_000
            )
