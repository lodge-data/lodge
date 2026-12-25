"""Run model bundle jobs: register a project file's bundle, start a draft, build a version.

Each job reads a whole bundle, up to ``model_bundle_max_bytes``. The bundle bytes move with no
database transaction open; the version or draft is then recorded in one short transaction as
the requesting person, after their authority is checked again. A job marks what it writes, so
a retry after a lost worker finds its own result instead of reporting a conflict with itself.
"""

from __future__ import annotations

import dataclasses
import logging
import shutil
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import copy_context
from dataclasses import dataclass
from typing import Any

import dramatiq
from dramatiq.middleware import Interrupt
from fastapi import HTTPException
from sqlmodel import Session, select

from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.confined_user import project_user_principal
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.runtime import (
    FAILURE_DEADLINE_EXCEEDED,
    FAILURE_ERROR,
    Claimed,
    RunCancellationRequested,
    RunDeadlineExceeded,
    RunLeaseLost,
    cancel_run,
    claim_run,
    complete_run,
    fail_run,
    lock_run_for_commit,
    report_progress,
    run_lease,
)
from backend.core.runtime.defer import defer_run
from backend.core.runtime.interruption import interruption_handoff_recorder
from backend.core.runtime.sessions import progress_session
from backend.models.access.users import User
from backend.models.modeling.bundle_jobs import (
    BUILD_SOURCE,
    REGISTER_FILE,
    START_SOURCE,
    ModelBundleJob,
)
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.models.projects.projects import Project
from backend.modules.modeling.artifact_versions import (
    own_staged_objects,
    record_bundle_version,
    record_file_lineage,
)
from backend.modules.modeling.bundle_job_kind import MODEL_BUNDLE_JOB_RUN_KIND as KIND
from backend.modules.modeling.bundle_staging import STAGE_PASSES, BundleSource, stage_bundle
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.item_editors import require_model_change_allowed
from backend.modules.modeling.source_service import (
    build_source,
    draft_to_build,
    record_built_version,
    require_revision,
    save_started_source,
    seed_source,
    start_base,
    started_payload_sha256,
)
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.permissions.data_access.record_admission import assert_governed
from backend.workers.runtime import get_session

logger = logging.getLogger(__name__)

#: Kept free on the worker's temporary disk beyond the job's own bytes.
DISK_HEADROOM_BYTES = 512 * 1024 * 1024
_disk_lock = threading.Lock()
_disk_reserved = 0


@dataclass(frozen=True)
class _Job:
    """The job's pinned inputs, read once so no transaction stays open around bundle I/O."""

    id: uuid.UUID
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    model_id: uuid.UUID
    actor_id: uuid.UUID
    operation: str
    request: dict[str, Any]


class _WaitForDisk(Exception):
    """The worker's temporary disk is busy with other bundles; offer the job again later."""


class _Tracker:
    """Reports bytes as the job moves, at most once a second, and notices cancellation."""

    def __init__(self, run_id: uuid.UUID, lease_token: uuid.UUID, lease) -> None:
        self.run_id, self.lease_token, self.lease = run_id, lease_token, lease
        # Progress is written on the worker's own connection, not the requester's.
        self.system_context = copy_context()
        self.total = 0
        self.last = 0.0

    def report(self, done: int, phase: str, *, force: bool = False) -> None:
        self.lease.check()
        now = time.monotonic()
        if not force and now - self.last < 1:
            return
        self.last = now
        self.system_context.copy().run(
            report_progress,
            KIND,
            self.run_id,
            lease_token=self.lease_token,
            done=done,
            total=max(self.total, done),
            stage=phase,
            session_factory=progress_session,
            cancel_requested_field="cancel_requested_at",
        )

    def checkpoint(self) -> None:
        self.lease.check()

    def finished(self) -> dict[str, int]:
        """The work counters of a job that did its work, written with its completion.

        Progress is written at most once a second, so the last bytes may not be. A retry that
        found its version already recorded did no work and keeps the earlier counters.
        """

        if not self.total:
            return {}
        return {"work_units_done": self.total, "work_units_total": self.total}

    def offset(self, start: int) -> Callable[[int, str], None]:
        return lambda done, phase: self.report(start + done, phase)


@contextmanager
def _reserved_disk(needed: int) -> Iterator[None]:
    """Hold ``needed`` bytes of temp disk while the block runs, or say why it must wait or fail."""

    global _disk_reserved
    usage = shutil.disk_usage(tempfile.gettempdir())
    if needed + DISK_HEADROOM_BYTES > usage.total:
        raise ModelAdmissionError(
            "bundle_exceeds_worker_disk",
            f"Processing this bundle needs {needed} bytes of worker disk, but the worker has "
            f"{usage.total} bytes in all.",
            status_code=507,
        )
    with _disk_lock:
        if needed + DISK_HEADROOM_BYTES > usage.free - _disk_reserved:
            raise _WaitForDisk
        _disk_reserved += needed
    try:
        yield
    finally:
        with _disk_lock:
            _disk_reserved -= needed


def _authorized_model(session: Session, job: _Job) -> ModelAsset:
    """The model, after checking the requester can still train it, as the request did."""

    person = session.get(User, job.actor_id)
    project = session.get(Project, job.project_id)
    model = session.get(ModelAsset, job.model_id)
    if (
        person is None
        or not person.is_active
        or person.force_password_change
        or project is None
        or model is None
        or model.archived_at is not None
    ):
        raise PermissionError("The requester no longer has access to this model")
    user = project_user_principal(person, project)
    verify_project_capability(session, project.id, user, "model.train", detail="Model not found")
    require_model_change_allowed(session, model, "model.train")
    verify_project_irb_active(
        session, project.id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    verify_project_export_controls(
        session, project.id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
    )
    return model


def _require_file_readable(session: Session, job: _Job, file_id: uuid.UUID) -> None:
    """The requester can still read the file's bytes, as the request checked when it queued."""

    from backend.api.files.access import readable_file_or_404

    person = session.get(User, job.actor_id)
    project = session.get(Project, job.project_id)
    if person is None or project is None:
        raise PermissionError("The requester no longer has access to this model")
    readable_file_or_404(session, job.project_id, file_id, project_user_principal(person, project))


def _job_version(session: Session, model: ModelAsset, job_id: uuid.UUID) -> ModelVersion | None:
    """The version an earlier attempt of this job already recorded, if one did."""

    return session.exec(
        select(ModelVersion).where(
            ModelVersion.model_id == model.id,
            ModelVersion.training_summary["bundle"]["bundle_job_id"].astext == str(job_id),  # type: ignore[index]
        )
    ).first()


def _marked(source: BundleSource, job: _Job, tracker: _Tracker) -> BundleSource:
    return dataclasses.replace(
        source,
        origin={**source.origin, "bundle_job_id": str(job.id)},
        checkpoint=tracker.checkpoint,
    )


def _register_file(job: _Job, tracker: _Tracker) -> dict[str, Any]:
    request = job.request
    with get_session() as session:
        assert_governed(session)
        model = _authorized_model(session, job)
        done = _job_version(session, model, job.id)
        if done is not None:
            return {"model_version_id": str(done.id)}
        _require_file_readable(session, job, uuid.UUID(request["file_id"]))
    size = int(request["size_bytes"])
    tracker.total = STAGE_PASSES * size
    blob_key = str(request["blob_key"])
    source = BundleSource(
        filename=str(request["filename"]),
        size_bytes=size,
        write_to=lambda target: get_object_storage().download_to(blob_key, target),
        origin={"source_file_id": str(request["file_id"])},
    )
    with _reserved_disk(size), project_storage_scope(job.tenant_id, job.project_id):
        staged = stage_bundle(model, _marked(source, job, tracker), progress=tracker.report)
    with project_storage_scope(job.tenant_id, job.project_id), get_session() as session:
        assert_governed(session)
        own_staged_objects(session, staged)
        model = _authorized_model(session, job)
        version = record_bundle_version(
            session,
            model=model,
            staged=staged,
            actor_id=job.actor_id,
            lineage=record_file_lineage(
                session, model=model, file_id=uuid.UUID(request["file_id"]), actor_id=job.actor_id
            ),
        )
        session.commit()
        return {"model_version_id": str(version.id)}


def _start_source(job: _Job, tracker: _Tracker) -> dict[str, Any]:
    expected = int(job.request["expected_revision"])
    version_id = job.request.get("version_id")
    with get_session() as session:
        assert_governed(session)
        model = _authorized_model(session, job)
        # One revision past the request may be this job's own write from an attempt that
        # died before finishing; the seeded tree's hash below tells which.
        resumed = model.source_revision == expected + 1
        head_sha256 = model.source_sha256
        if not resumed:
            require_revision(model, expected)
        base = start_base(session, model, version_id=uuid.UUID(version_id) if version_id else None)
    tracker.total = base.artifact_size_bytes if base is not None else 0
    tree = seed_source(
        model, base, lambda read: tracker.report(read, "Reading the version's files")
    )
    if resumed:
        if head_sha256 != started_payload_sha256(tree, expected):
            require_revision(model, expected)
        return {"source_revision": expected + 1}
    with get_session() as session:
        assert_governed(session)
        model = _authorized_model(session, job)
        saved = save_started_source(session, model, tree, expected_revision=expected)
        session.commit()
        return {"source_revision": saved.revision}


def _build_source(job: _Job, tracker: _Tracker) -> dict[str, Any]:
    expected = int(job.request["expected_revision"])
    with get_session() as session:
        assert_governed(session)
        model = _authorized_model(session, job)
        done = _job_version(session, model, job.id)
        if done is not None:
            return {"model_version_id": str(done.id)}
        draft = draft_to_build(session, model, expected_revision=expected)
    base_size = draft.base.artifact_size_bytes if draft.base is not None else 0
    tracker.total = base_size + STAGE_PASSES * base_size
    # The built archive is about the base's size; the base itself streams from storage.
    with _reserved_disk(base_size + 64 * 1024 * 1024):
        archive, source = build_source(
            model, draft, lambda read: tracker.report(read, "Packing the source over its base")
        )
        with archive, project_storage_scope(job.tenant_id, job.project_id):
            tracker.total = base_size + STAGE_PASSES * source.size_bytes
            staged = stage_bundle(
                model, _marked(source, job, tracker), progress=tracker.offset(base_size)
            )
    with project_storage_scope(job.tenant_id, job.project_id), get_session() as session:
        assert_governed(session)
        own_staged_objects(session, staged)
        model = _authorized_model(session, job)
        version = record_built_version(session, model, draft, staged, actor_id=job.actor_id)
        session.commit()
        return {"model_version_id": str(version.id)}


_OPERATIONS: dict[str, Callable[[_Job, _Tracker], dict[str, Any]]] = {
    REGISTER_FILE: _register_file,
    START_SOURCE: _start_source,
    BUILD_SOURCE: _build_source,
}


def _refusal(exc: Exception) -> tuple[str, str, int]:
    """The stable code, operator-readable message, and HTTP status of a refused job."""

    if isinstance(exc, ModelAdmissionError):
        return exc.code, exc.message, exc.status_code
    if isinstance(exc, HTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            return (
                str(detail.get("code") or "request_refused"),
                str(detail.get("message") or detail),
                exc.status_code,
            )
        return "request_refused", str(detail), exc.status_code
    if isinstance(exc, PermissionError):
        return "bundle_job_forbidden", str(exc), 403
    if isinstance(exc, RunDeadlineExceeded):
        return (
            "bundle_job_deadline_exceeded",
            "The job ran past its time limit. Retry with a smaller bundle or ask an administrator.",
            504,
        )
    return (
        "bundle_job_failed",
        "The job could not be completed. Retry it, or ask an administrator.",
        500,
    )


def _load(run_id: uuid.UUID) -> _Job:
    with get_session() as session:
        row = session.get(ModelBundleJob, run_id)
        if row is None:
            raise ValueError("Model bundle job is unavailable")
        return _Job(
            id=row.id,
            tenant_id=row.tenant_id,
            project_id=row.project_id,
            model_id=row.model_id,
            actor_id=row.requested_by,
            operation=row.operation,
            request=dict(row.request),
        )


def _end(
    run_id: uuid.UUID, lease_token: uuid.UUID, lease, write: Callable[..., None], **fields: Any
) -> None:
    """Commit one fenced terminal write, ``write(session, KIND, run_id, lease_token, **fields)``."""

    lease.prepare_terminalization()
    with get_session() as session:
        lock_run_for_commit(session, KIND, run_id, lease_token)
        write(session, KIND, run_id, lease_token=lease_token, **fields)
        session.commit()


def _fail(run_id: uuid.UUID, token: uuid.UUID, lease, exc: Exception) -> None:
    code, message, status = _refusal(exc)
    if code == "bundle_job_failed":
        logger.exception("Model bundle job %s failed", run_id)
    else:
        logger.info("Model bundle job %s refused: %s", run_id, code)
    _end(
        run_id,
        token,
        lease,
        fail_run,
        error=message,
        failure_kind=FAILURE_DEADLINE_EXCEEDED
        if isinstance(exc, RunDeadlineExceeded)
        else FAILURE_ERROR,
        values={"phase": "Failed", "error_code": code, "error_status": status},
    )


def execute_bundle_job(run_id: uuid.UUID) -> None:
    """Claim and run one job to a terminal state, or hand it back to wait for disk."""
    from backend.workers.access_context import require_system_access

    require_system_access()
    with get_session() as session:
        claim = claim_run(session, KIND, run_id)
        session.commit()
    if not isinstance(claim, Claimed):
        return
    token = claim.lease_token
    with run_lease(KIND, run_id, lease_token=token) as lease:
        tracker = _Tracker(run_id, token, lease)
        try:
            job = _load(run_id)
            tracker.report(0, "Starting", force=True)
            with (
                tenant_scope(job.tenant_id),
                principal_scope(AccessPrincipal("user", str(job.actor_id))),
            ):
                result = _OPERATIONS[job.operation](job, tracker)
        except RunLeaseLost:
            raise
        except _WaitForDisk:
            logger.info("Model bundle job %s waits for worker disk space", run_id)
            _end(run_id, token, lease, defer_run, values={"phase": "Waiting for worker disk space"})
            return
        except Interrupt as exc:
            # A worker shutdown or time limit stops this attempt, not the job: hand it back to the
            # queue so recovery offers it again, then let the interruption end the actor. The
            # recorder logs its own failures, so the interruption is never masked.
            logger.warning("Model bundle job %s interrupted: %s", run_id, type(exc).__name__)
            interruption_handoff_recorder(get_session, KIND, label="model bundle job")(
                run_id=run_id,
                lease_token=token,
                message=f"worker interrupted: {type(exc).__name__}",
            )
            raise
        except RunCancellationRequested:
            _end(
                run_id, token, lease, cancel_run, status="cancelled", values={"phase": "Cancelled"}
            )
            return
        except Exception as exc:
            _fail(run_id, token, lease, exc)
            return
        # The result is already committed, so a cancellation that arrives now is too late.
        _end(
            run_id,
            token,
            lease,
            complete_run,
            status="succeeded",
            values={"phase": "Complete", "result": result, **tracker.finished()},
        )


@dramatiq.actor(
    queue_name="modeling", max_retries=0, time_limit=7_800_000, notify_shutdown=True
)  # 2h10m
def run_model_bundle_job(run_id: str, project_branch_id: str | None = None) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument

    branch_id = resolve_project_branch_argument(project_branch_id)
    with selected_branch_scope(branch_id):
        execute_bundle_job(uuid.UUID(run_id))


__all__ = ["execute_bundle_job", "run_model_bundle_job"]
