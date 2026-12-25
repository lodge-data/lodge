"""The runner side of a self-hosted run: claim, heartbeat, outputs, completion.

Exactly one runner owns a run. A claim takes a run that is waiting for a runner
under ``FOR UPDATE SKIP LOCKED`` and moves it out of ``awaiting_runner`` in the
same transaction, so two runners polling at once never take the same run, and
a run the lifecycle lane is examining is skipped until the next poll. Every
later request must present the run's lease token. A lapsed lease stays usable
until the lifecycle lane fails the run as ``runner_lost``. After that, or once
the run ended any other way, the runner is refused with 409 and must stop.

Completion only records the runner's outcome and wakes the run's lifecycle
lane, which finalizes or ends the run (``backend.workers.model_run_self_hosted``).
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pyarrow.parquet as pq
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import (
    ModelComputeProvider,
    ModelRun,
    ModelRunStatus,
)
from backend.models.modeling.runners import ModelComputeRunner
from backend.modules.modeling.contracts import environment_for
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.lifecycle_lanes import wake_if_idle
from backend.modules.modeling.runner_contracts import (
    RunnerCompletion,
    RunnerHeartbeat,
    RunnerMetrics,
    RunnerResultManifest,
)
from backend.modules.modeling.runner_leases import (
    holds_lease,
    new_lease,
    renewed_expiry,
    runner_state,
    set_runner_state,
)
from backend.modules.modeling.self_hosted_staging import run_output_key
from backend.modules.modeling.tracking import record_metric_points
from backend.modules.object_storage import get_object_storage, project_storage_scope

AWAITING_RUNNER = "awaiting_runner"
RESULT_MANIFEST_NAME = "result-manifest.json"
RUN_LOG_NAME = "run.log"
_CANDIDATES = 10
_TERMINAL = {
    ModelRunStatus.SUCCEEDED.value,
    ModelRunStatus.FAILED.value,
    ModelRunStatus.CANCELLED.value,
}


@dataclass(frozen=True)
class RunnerIdentity:
    """The authenticated runner a protocol request acts as."""

    id: uuid.UUID
    tenant_id: uuid.UUID | None
    name: str
    labels: tuple[str, ...]
    last_seen_version: str | None = None


class RunnerProtocolError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class ClaimedRun:
    run: ModelRun
    lease_token: str
    lease_expires_at: datetime


def _environments(runner: RunnerIdentity, requested: list[str]) -> list[str]:
    labels = sorted(set(runner.labels) & set(requested))
    return [environment_for(label) for label in labels]


def _waiting(runner: RunnerIdentity, environments: list[str]) -> list[Any]:
    return [
        ModelRun.provider == ModelComputeProvider.SELF_HOSTED.value,
        ModelRun.status == ModelRunStatus.PROVISIONING.value,
        ModelRun.phase == AWAITING_RUNNER,
        col(ModelRun.cancel_requested_at).is_(None),
        ModelRun.tenant_id == runner.tenant_id,
        col(ModelRun.run_spec)["compute"]["environment_id"].astext.in_(environments),
    ]


def claim_run(
    session_factory: Callable[[], Any], runner: RunnerIdentity, requested_labels: list[str]
) -> ClaimedRun | None:
    """Take the oldest waiting run this runner may execute, or None."""

    environments = _environments(runner, requested_labels)
    if not environments:
        return None
    with session_factory() as session:
        candidates = session.exec(
            select(ModelRun.id, ModelRun.project_branch_id)
            .where(*_waiting(runner, environments))
            .order_by(col(ModelRun.admitted_at).asc())
            .limit(_CANDIDATES)
            .execution_options(include_all_project_branches=True)
        ).all()
    for run_id, branch_id in candidates:
        with selected_branch_scope(branch_id), session_factory() as session:
            claimed = _claim_one(session, runner, run_id, environments)
            if claimed is not None:
                return claimed
    return None


def _claim_one(
    session: Session, runner: RunnerIdentity, run_id: uuid.UUID, environments: list[str]
) -> ClaimedRun | None:
    run = session.exec(
        select(ModelRun)
        .where(ModelRun.id == run_id, *_waiting(runner, environments))
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if run is None:
        session.rollback()
        return None
    from backend.models.projects.projects import Project
    from backend.modules.managed_pipelines.actor_access import actor_reader
    from backend.modules.modeling.snapshot_access import require_run

    project = session.get(Project, run.project_id)
    if project is None:
        raise RunnerProtocolError(
            "model_project_unavailable", "Model project unavailable", status_code=403
        )
    with actor_reader(session, project, run.requested_by) as reader:
        require_run(reader, run)
    now = utcnow()
    token, digest, expires = new_lease(now)
    set_runner_state(
        run,
        {
            "runner_id": str(runner.id),
            "runner_name": runner.name,
            "lease_token_sha256": digest,
            "lease_expires_at": expires.isoformat(),
            "claimed_at": now.isoformat(),
            "last_heartbeat_at": None,
            "outputs": {},
        },
    )
    run.phase = "runner_claimed"
    run.provider_job_id = f"runner:{runner.id}"
    run.progress = {
        "message": f"Starting on {runner.name}",
        "percent": 0,
        "runner_name": runner.name,
    }
    wake_if_idle(run)
    session.add(run)
    session.commit()
    session.refresh(run)
    session.expunge(run)
    return ClaimedRun(run=run, lease_token=token, lease_expires_at=expires)


def _owned_run(
    session: Session,
    runner: RunnerIdentity,
    run_id: uuid.UUID,
    lease_token: str,
    *,
    reject_after_outcome: bool = True,
) -> ModelRun:
    run = session.exec(
        select(ModelRun)
        .where(ModelRun.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if (
        run is None
        or run.provider != ModelComputeProvider.SELF_HOSTED.value
        or run.tenant_id != runner.tenant_id
    ):
        raise RunnerProtocolError("run_not_found", "Run not found", status_code=404)
    state = runner_state(run)
    if not holds_lease(state, runner.id, lease_token):
        raise RunnerProtocolError("lease_lost", "This runner no longer holds the run's lease")
    if run.status in _TERMINAL:
        raise RunnerProtocolError("run_finished", f"The run already ended as {run.status}")
    if reject_after_outcome and "outcome" in state:
        raise RunnerProtocolError("run_finished", "The run already reported its outcome")
    return run


def record_heartbeat(
    session: Session, runner: RunnerIdentity, run_id: uuid.UUID, body: RunnerHeartbeat
) -> tuple[bool, datetime]:
    """Renew the lease and record progress; returns (cancel requested, lease expiry)."""

    run = _owned_run(session, runner, run_id, body.lease_token)
    state = runner_state(run)
    now = utcnow()
    expires = renewed_expiry(now)
    state.update(lease_expires_at=expires.isoformat(), last_heartbeat_at=now.isoformat())
    set_runner_state(run, state)
    if run.status == ModelRunStatus.PROVISIONING.value:
        run.status = ModelRunStatus.RUNNING.value
        run.started_at = now
    if run.status == ModelRunStatus.RUNNING.value:
        run.phase = "runner_running"
    run.progress = {
        **{key: value for key, value in run.progress.items() if key != "percent"},
        "message": body.progress.message,
        "percent": body.progress.percent,
        "runner_phase": body.phase,
        "runner_name": runner.name,
    }
    session.add(run)
    session.commit()
    return run.cancel_requested_at is not None, expires


def record_run_metrics(
    session: Session, runner: RunnerIdentity, run_id: uuid.UUID, body: RunnerMetrics
) -> int:
    """Store the metric points a runner reports; the lease is checked as for any request."""

    run = _owned_run(session, runner, run_id, body.lease_token)
    try:
        accepted = record_metric_points(session, run, body.points)
    except ModelAdmissionError as exc:
        session.rollback()
        raise RunnerProtocolError(exc.code, exc.message, status_code=exc.status_code) from exc
    session.commit()
    return accepted


def check_output_lease(
    session: Session, runner: RunnerIdentity, run_id: uuid.UUID, lease_token: str
) -> ModelRun:
    """The run an upload is for, refused unless this runner holds its live lease."""

    run = _owned_run(session, runner, run_id, lease_token)
    return run


def record_output(
    session: Session,
    runner: RunnerIdentity,
    run_id: uuid.UUID,
    lease_token: str,
    *,
    name: str,
    sha256: str,
    size_bytes: int,
) -> None:
    run = _owned_run(session, runner, run_id, lease_token)
    state = runner_state(run)
    outputs = dict(state.get("outputs") or {})
    outputs[name] = {
        "key": run_output_key(run, name),
        "sha256": sha256,
        "size_bytes": size_bytes,
        "uploaded_at": utcnow().isoformat(),
    }
    state["outputs"] = outputs
    set_runner_state(run, state)
    session.add(run)
    session.commit()


def _outcome_of(body: RunnerCompletion) -> dict[str, Any]:
    return {
        "status": body.status,
        "error_message": body.error_message,
        "result_manifest": (
            body.result_manifest.model_dump(mode="json") if body.result_manifest else None
        ),
    }


def _uploaded_output(
    run: ModelRun, state: dict[str, Any], filename: str, sha256: str, size_bytes: int
) -> dict[str, Any]:
    uploaded = (state.get("outputs") or {}).get(filename)
    if uploaded is None:
        raise RunnerProtocolError(
            "output_missing",
            f"Output {filename!r} was not uploaded for this run",
            status_code=422,
        )
    if uploaded["sha256"] != sha256 or uploaded["size_bytes"] != size_bytes:
        raise RunnerProtocolError(
            "output_mismatch",
            f"Output {filename!r} does not match its uploaded SHA-256 or size",
            status_code=422,
        )
    return uploaded


def _verify_predictions(run: ModelRun, state: dict[str, Any], predictions: Any) -> None:
    uploaded = _uploaded_output(
        run, state, predictions.filename, predictions.sha256, predictions.size_bytes
    )
    with project_storage_scope(run.tenant_id, run.project_id):
        payload = get_object_storage().get(uploaded["key"])
    try:
        metadata = pq.read_metadata(io.BytesIO(payload))
    except Exception as exc:
        raise RunnerProtocolError(
            "output_invalid", f"{predictions.filename!r} is not a Parquet file", status_code=422
        ) from exc
    columns = list(metadata.schema.to_arrow_schema().names)
    if metadata.num_rows != predictions.row_count or columns != predictions.columns:
        raise RunnerProtocolError(
            "output_mismatch",
            f"{predictions.filename!r} holds {metadata.num_rows} rows and columns {columns}, "
            "not what the result manifest reports",
            status_code=422,
        )


def _verify_result(run: ModelRun, state: dict[str, Any], manifest: RunnerResultManifest) -> bytes:
    if (
        manifest.run_id != run.id
        or manifest.model_id != run.model_id
        or manifest.run_kind != run.run_kind
    ):
        raise RunnerProtocolError(
            "result_mismatch", "The result manifest names a different run", status_code=422
        )
    if manifest.predictions is not None:
        _verify_predictions(run, state, manifest.predictions)
    if manifest.bundle is not None:
        for part in manifest.bundle.parts:
            _uploaded_output(run, state, part.filename, part.sha256, part.size_bytes)
    return json.dumps(
        manifest.model_dump(mode="json", exclude_none=True), sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def complete_run(
    session: Session, runner: RunnerIdentity, run_id: uuid.UUID, body: RunnerCompletion
) -> uuid.UUID:
    """Record the runner's outcome and wake the lifecycle lane; idempotent per outcome."""

    run = session.exec(
        select(ModelRun)
        .where(ModelRun.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    state = runner_state(run) if run is not None else {}
    outcome = _outcome_of(body)
    if (
        run is not None
        and holds_lease(state, runner.id, body.lease_token)
        and state.get("outcome", {}).get("report") == outcome
    ):
        session.rollback()
        return run.id
    run = _owned_run(session, runner, run_id, body.lease_token, reject_after_outcome=False)
    if "outcome" in state:
        raise RunnerProtocolError("already_completed", "The run already reported another outcome")
    if body.result_manifest is not None:
        result_bytes = _verify_result(run, state, body.result_manifest)
        with project_storage_scope(run.tenant_id, run.project_id):
            get_object_storage().put(
                run_output_key(run, RESULT_MANIFEST_NAME),
                result_bytes,
                content_type="application/json",
            )
    state["outcome"] = {"report": outcome, "reported_at": utcnow().isoformat()}
    set_runner_state(run, state)
    run.phase = "runner_completed" if body.status == "succeeded" else f"runner_{body.status}"
    run.progress = {
        **run.progress,
        "message": "Writing results" if body.status == "succeeded" else "Finishing",
    }
    wake_if_idle(run)
    session.add(run)
    session.commit()
    return run.id


def touch_runner_version(session: Session, runner_id: uuid.UUID, version: str) -> None:
    runner = session.get(ModelComputeRunner, runner_id)
    if runner is not None and runner.last_seen_version != version:
        runner.last_seen_version = version
        session.add(runner)
        session.commit()


__all__ = [
    "AWAITING_RUNNER",
    "RESULT_MANIFEST_NAME",
    "RUN_LOG_NAME",
    "ClaimedRun",
    "RunnerIdentity",
    "RunnerProtocolError",
    "check_output_lease",
    "claim_run",
    "complete_run",
    "record_heartbeat",
    "record_output",
    "record_run_metrics",
    "touch_runner_version",
]
