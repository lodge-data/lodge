"""The protocol a self-hosted runner speaks to Lodge.

Every route takes ``authenticated_runner`` and nothing else: a runner token,
never a user session. The runner's tenant is the request's tenant, and each run
is read inside its own project branch. See ``runner_protocol`` for the claim and
lease rules and ``docs/operations/self-hosted-model-runners.md`` for the flow.
"""

from __future__ import annotations

import hashlib
import uuid
from tempfile import SpooledTemporaryFile

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Request, status
from fastapi.responses import Response
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from backend.api.deps import get_session
from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.runner_auth import authenticated_runner
from backend.config import settings
from backend.core.db.session import get_control_session
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.modeling.runner_contracts import (
    OUTPUT_NAME_PATTERN,
    RunnerClaimRequest,
    RunnerClaimResponse,
    RunnerCompletion,
    RunnerCompletionRead,
    RunnerHeartbeat,
    RunnerHeartbeatResponse,
    RunnerMetrics,
    RunnerMetricsRead,
    RunnerOutputRead,
)
from backend.modules.modeling.runner_inference import (
    claim_inference,
    complete_inference,
    heartbeat_inference,
    inference_branch,
    record_capabilities,
)
from backend.modules.modeling.runner_inference_contracts import (
    RunnerInferenceClaim,
    RunnerInferenceCompletion,
    RunnerInferenceHeartbeat,
)
from backend.modules.modeling.runner_manifest import (
    CapabilitySigningUnavailable,
    build_runner_manifest,
)
from backend.modules.modeling.runner_protocol import (
    RESULT_MANIFEST_NAME,
    RunnerIdentity,
    RunnerProtocolError,
    check_output_lease,
    claim_run,
    complete_run,
    record_heartbeat,
    record_output,
    record_run_metrics,
    touch_runner_version,
)
from backend.modules.modeling.self_hosted_staging import run_output_key
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.workers.model_run_scope import run_branch_id
from backend.workers.modeling import dispatch_model_run

router = APIRouter(prefix="/model-runners", tags=["model-runners"], route_class=ModelingRoute)

_SPOOL_BYTES = 8 * 1024 * 1024
_HEARTBEAT_DB_TIMEOUT_MS = 5_000


def _raise(exc: RunnerProtocolError) -> None:
    raise HTTPException(
        status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}
    ) from exc


def _branch_of(run_id: uuid.UUID) -> uuid.UUID | None:
    return run_branch_id(run_id, get_session)


@router.post(
    "/claim",
    response_model=RunnerClaimResponse | RunnerInferenceClaim,
    responses={204: {"description": "No claim is available for this runner"}},
)
async def claim_model_run(
    body: RunnerClaimRequest,
    runner: RunnerIdentity = Depends(authenticated_runner),
) -> RunnerClaimResponse | RunnerInferenceClaim | Response:
    """Claim the oldest matching run when the host is available, or return 204."""

    def claim() -> RunnerClaimResponse | RunnerInferenceClaim | None:
        if runner.last_seen_version != body.runner_version:
            with get_session() as session:
                touch_runner_version(session, runner.id, body.runner_version)
        with get_session() as session:
            record_capabilities(session, runner, body.inference_capabilities)
        inference = claim_inference(get_session, runner, body.inference_capabilities)
        if inference is not None:
            return inference
        if not body.available:
            return None
        claimed = claim_run(get_session, runner, body.labels)
        if claimed is None:
            return None
        dispatch_model_run(claimed.run.id, session_factory=get_session)
        return RunnerClaimResponse(
            run_id=claimed.run.id,
            lease_token=claimed.lease_token,
            lease_expires_at=claimed.lease_expires_at,
            heartbeat_interval_seconds=settings.model_runner_heartbeat_interval_seconds,
            manifest=build_runner_manifest(claimed.run),
        )

    try:
        response = await run_in_threadpool(claim)
    except CapabilitySigningUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RunnerProtocolError as exc:
        _raise(exc)
    if response is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return response


@router.post("/runs/{run_id}/heartbeat", response_model=RunnerHeartbeatResponse)
async def heartbeat_model_run(
    run_id: uuid.UUID,
    body: RunnerHeartbeat,
    runner: RunnerIdentity = Depends(authenticated_runner),
) -> RunnerHeartbeatResponse:
    """Renew the lease and report progress; the answer carries cancellation."""

    def beat() -> RunnerHeartbeatResponse:
        branch_id = run_branch_id(run_id, get_control_session)
        with selected_branch_scope(branch_id), get_control_session() as session:
            # A locked run must fail quickly enough for another beat to retry
            # within its lease, rather than parking the reserved control pool.
            session.execute(text(f"SET LOCAL statement_timeout = '{_HEARTBEAT_DB_TIMEOUT_MS}ms'"))
            session.execute(text(f"SET LOCAL lock_timeout = '{_HEARTBEAT_DB_TIMEOUT_MS}ms'"))
            cancel_requested, expires = record_heartbeat(session, runner, run_id, body)
        return RunnerHeartbeatResponse(cancel_requested=cancel_requested, lease_expires_at=expires)

    try:
        return await run_in_threadpool(beat)
    except RunnerProtocolError as exc:
        _raise(exc)
        raise


@router.post("/runs/{run_id}/metrics", response_model=RunnerMetricsRead)
async def log_model_run_metrics(
    run_id: uuid.UUID,
    body: RunnerMetrics,
    runner: RunnerIdentity = Depends(authenticated_runner),
) -> RunnerMetricsRead:
    """Store per-step metric values the model reported while running."""

    def log() -> int:
        with selected_branch_scope(_branch_of(run_id)), get_session() as session:
            return record_run_metrics(session, runner, run_id, body)

    try:
        return RunnerMetricsRead(accepted=await run_in_threadpool(log))
    except RunnerProtocolError as exc:
        _raise(exc)
        raise


@router.put("/runs/{run_id}/outputs/{name}", response_model=RunnerOutputRead)
async def upload_model_run_output(
    run_id: uuid.UUID,
    request: Request,
    name: str = Path(pattern=OUTPUT_NAME_PATTERN),
    lease_token: str = Header(alias="X-Lodge-Lease-Token", min_length=1, max_length=128),
    runner: RunnerIdentity = Depends(authenticated_runner),
) -> RunnerOutputRead:
    """Store one output file under the run's output prefix; the body is the raw bytes."""

    if name == RESULT_MANIFEST_NAME:
        raise HTTPException(
            status_code=422,
            detail={"code": "output_name_reserved", "message": f"{name} is written by Lodge"},
        )
    limit = settings.model_runner_max_output_bytes
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise HTTPException(
            status_code=413,
            detail={"code": "output_too_large", "message": f"Outputs are limited to {limit} bytes"},
        )
    branch_id = await run_in_threadpool(_branch_of, run_id)

    def check() -> tuple[uuid.UUID | None, uuid.UUID, str]:
        with selected_branch_scope(branch_id), get_session() as session:
            run = check_output_lease(session, runner, run_id, lease_token)
            return run.tenant_id, run.project_id, run_output_key(run, name)

    try:
        tenant_id, project_id, key = await run_in_threadpool(check)
    except RunnerProtocolError as exc:
        _raise(exc)
        raise
    digest = hashlib.sha256()
    size = 0
    with SpooledTemporaryFile(max_size=_SPOOL_BYTES, mode="w+b") as spool:
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise HTTPException(
                    status_code=413,
                    detail={
                        "code": "output_too_large",
                        "message": f"Outputs are limited to {limit} bytes",
                    },
                )
            digest.update(chunk)
            spool.write(chunk)
        spool.seek(0)

        def store() -> None:
            with selected_branch_scope(branch_id), get_session() as session:
                check_output_lease(session, runner, run_id, lease_token)
                with project_storage_scope(tenant_id, project_id):
                    get_object_storage().put(key, spool, content_type="application/octet-stream")
                record_output(
                    session,
                    runner,
                    run_id,
                    lease_token,
                    name=name,
                    sha256=digest.hexdigest(),
                    size_bytes=size,
                )

        try:
            await run_in_threadpool(store)
        except RunnerProtocolError as exc:
            _raise(exc)
            raise
    return RunnerOutputRead(name=name, sha256=digest.hexdigest(), size_bytes=size)


@router.post("/runs/{run_id}/complete", response_model=RunnerCompletionRead)
async def complete_model_run(
    run_id: uuid.UUID,
    body: RunnerCompletion,
    runner: RunnerIdentity = Depends(authenticated_runner),
) -> RunnerCompletionRead:
    """Report the run's outcome; Lodge finalizes the result and ends the run."""

    def complete() -> None:
        with selected_branch_scope(_branch_of(run_id)), get_session() as session:
            complete_run(session, runner, run_id, body)
        dispatch_model_run(run_id, session_factory=get_session)

    try:
        await run_in_threadpool(complete)
    except RunnerProtocolError as exc:
        _raise(exc)
        raise
    return RunnerCompletionRead()


@router.post("/inference/{request_id}/heartbeat", response_model=RunnerHeartbeatResponse)
async def heartbeat_runner_inference(
    request_id: uuid.UUID,
    body: RunnerInferenceHeartbeat,
    runner: RunnerIdentity = Depends(authenticated_runner),
) -> RunnerHeartbeatResponse:
    def beat() -> RunnerHeartbeatResponse:
        branch = inference_branch(get_control_session, request_id)
        with selected_branch_scope(branch), get_control_session() as session:
            session.execute(text(f"SET LOCAL statement_timeout = '{_HEARTBEAT_DB_TIMEOUT_MS}ms'"))
            session.execute(text(f"SET LOCAL lock_timeout = '{_HEARTBEAT_DB_TIMEOUT_MS}ms'"))
            expires = heartbeat_inference(session, runner, request_id, body.lease_token)
        return RunnerHeartbeatResponse(cancel_requested=False, lease_expires_at=expires)

    try:
        return await run_in_threadpool(beat)
    except RunnerProtocolError as exc:
        _raise(exc)
        raise


@router.post("/inference/{request_id}/complete", response_model=RunnerCompletionRead)
async def complete_runner_inference(
    request_id: uuid.UUID,
    body: RunnerInferenceCompletion,
    runner: RunnerIdentity = Depends(authenticated_runner),
) -> RunnerCompletionRead:
    def complete() -> None:
        branch = inference_branch(get_session, request_id)
        with selected_branch_scope(branch), get_session() as session:
            complete_inference(session, runner, request_id, body)

    try:
        await run_in_threadpool(complete)
    except RunnerProtocolError as exc:
        _raise(exc)
        raise
    return RunnerCompletionRead()
