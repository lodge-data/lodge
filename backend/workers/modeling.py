"""Short-lived workers that run Lodge model runs on their compute provider.

Azure ML runs are submitted and polled here. A self-hosted run takes the same
claimed attempt and hands it to ``backend.workers.model_run_self_hosted``.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from tempfile import SpooledTemporaryFile

import dramatiq
from dramatiq.middleware import Interrupt
from sqlmodel import Session

import backend.workers.runtime as runtime
from backend.config import settings
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelComputeProfile, ModelRunStatus, ModelVersion
from backend.models.modeling.telemetry import ModelRunTelemetrySample
from backend.modules.modeling.azure_ml import (
    AzureMLJobConfig,
    AzureMLJobsClient,
    AzureMLRequestError,
    build_command_job_payload,
)
from backend.modules.modeling.claim_lane import (
    begin_attempt,
    claim_row,
    owned,
    release,
)
from backend.modules.modeling.cost_reconciliation import first_attempt_at
from backend.modules.modeling.finalization import (
    DETERMINISTIC_FINALIZATION_ERRORS,
    ModelFinalizationFailed,
    finalize_succeeded_run,
)
from backend.modules.modeling.lifecycle_lanes import (
    DISPATCH_LEASE_SECONDS,
    RUN_LIFECYCLE_LANE,
    execution_lease_seconds,
    schedule_successor,
)
from backend.modules.modeling.staging import (
    azure_ml_staging_backend,
    datastore_uri,
    stage_run_inputs,
)
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.workers.model_run_reconciliation import (
    TERMINAL_RUN_STATUSES,
    _ambiguous_create_error,
    _job_name,
    azure_status,
    cancel_absent_provider_run,
    commit_run,
    estimated_cost,
    fail_run,
    handoff_interrupted_reconciliation,
    handoff_interrupted_submission,
    retry_reconciliation,
)
from backend.workers.model_run_scope import parse_run_id as _parse_run_id
from backend.workers.model_run_scope import run_branch_id
from backend.workers.model_run_scope import with_model_run_branch as _with_model_run_branch
from backend.workers.model_run_self_hosted import (
    is_self_hosted_run,
    reconcile_self_hosted_run,
    submit_self_hosted_run,
)

logger = logging.getLogger(__name__)

_TERMINAL_AZURE_STATUS = {"Completed", "Failed", "Canceled", "NotResponding"}
_SUCCESS_AZURE_STATUS = {"Completed"}
_CANCELLED_AZURE_STATUS = {"Canceled"}


def _client() -> AzureMLJobsClient:
    return AzureMLJobsClient(AzureMLJobConfig.from_settings(settings))


@dramatiq.actor(
    queue_name="modeling",
    max_retries=0,
    time_limit=300_000,
    notify_shutdown=True,
)
@_with_model_run_branch
def submit_model_run(run_id: str, claim_token: str | None = None) -> None:
    """Stage exact inputs and create one ephemeral Azure ML command job.

    Only a lifecycle claim dispatches this actor; a delivery without the run's
    current token returns without acting.
    """

    parsed = _parse_run_id(run_id)
    if parsed is None:
        return
    token = begin_attempt(
        runtime.get_session,
        RUN_LIFECYCLE_LANE,
        parsed,
        claim_token,
        lease_seconds=execution_lease_seconds(submit_model_run),
    )
    if token is None:
        return
    if is_self_hosted_run(parsed):
        submit_self_hosted_run(parsed, token)
        return
    provider_submission_started = False
    try:
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, parsed, token)
            if run is None:
                return
            if run.status != ModelRunStatus.QUEUED.value:
                schedule_successor(session, RUN_LIFECYCLE_LANE, run, 0)
                session.add(run)
                commit_run(session)
                return
            if run.cancel_requested_at is not None:
                run.status = ModelRunStatus.CANCELLED.value
                run.phase = "cancelled_before_submission"
                run.completed_at = utcnow()
                run.actual_cost_microusd = 0
                run.cost_reconciliation_status = "not_incurred"
                run.cost_reconciled_at = utcnow()
                release(RUN_LIFECYCLE_LANE, run, None)
                session.add(run)
                commit_run(session)
                return
            profile = session.get(ModelComputeProfile, run.compute_profile_id)
            if profile is None or not profile.enabled:
                raise RuntimeError("admitted compute profile is missing or disabled")
            run.status = ModelRunStatus.PROVISIONING.value
            run.phase = "staging_inputs"
            run.progress = {"message": "Staging immutable inputs", "percent": 5}
            session.add(run)
            commit_run(session)
            from backend.modules.modeling.snapshot_inputs import prepare_run_inputs

            prepare_run_inputs(session, run)
            commit_run(session)
            run_spec = run.run_spec
            tenant_id = run.tenant_id
            model_id = run.model_id
            project_id = run.project_id
            max_runtime_seconds = run.max_runtime_seconds
            requested_instances = run.requested_instances
            tier = profile.tier
            instance_type = profile.instance_type
            region = profile.region
            quota_name = profile.quota_name
            required_cores = profile.cores_per_instance * requested_instances
            environment_id = profile.environment_id
            runner_kind = profile.runner_kind
            runner_module = profile.runner_module
            code_id = profile.code_id
            gpu_count_per_instance = profile.gpu_count_per_instance
            identity_resource_id = AzureMLJobConfig.from_settings(settings).job_identity_resource_id
            source_version = (
                session.get(ModelVersion, run.source_model_version_id)
                if run.source_model_version_id is not None
                else None
            )
            source_artifact_key = source_version.artifact_key if source_version else None

        client = _client()
        quota_snapshot = client.check_quota(
            location=region,
            quota_name=quota_name,
            required_cores=required_cores,
            tier=tier,
        )
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, parsed, token)
            if run is None:
                return
            run.provider_state = {"quota_preflight": quota_snapshot}
            run.phase = "azure_quota_confirmed"
            run.progress = {
                "message": "Azure quota confirmed; staging immutable inputs",
                "percent": 3,
            }
            session.add(run)
            commit_run(session)

        staging = azure_ml_staging_backend(settings)
        with project_storage_scope(tenant_id, project_id):
            with runtime.get_session() as session:
                run = owned(session, RUN_LIFECYCLE_LANE, parsed, token)
                if run is None:
                    return
                from backend.modules.modeling.snapshot_access import require_run

                require_run(session, run)
                manifest_uri, input_uris, output_uri = stage_run_inputs(
                    session,
                    run_id=str(parsed),
                    run_spec=run_spec,
                    destination=staging,
                    datastore_name=settings.model_azure_staging_datastore,
                )
            if source_artifact_key is not None:
                artifact_key = f"runs/{parsed}/inputs/model.joblib"
                source_storage = get_object_storage()
                with SpooledTemporaryFile(max_size=64 * 1024 * 1024, mode="w+b") as spool:
                    source_storage.download_to(source_artifact_key, spool)
                    spool.seek(0)
                    staging.put(
                        artifact_key,
                        spool,
                        content_type="application/octet-stream",
                    )
                input_uris["model"] = datastore_uri(
                    settings.model_azure_staging_datastore,
                    artifact_key,
                )
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, parsed, token)
            if run is None:
                return
            require_run(session, run)
        payload = build_command_job_payload(
            display_name=f"Lodge model run {parsed}",
            experiment_name=f"lodge-model-{model_id}",
            code_id=code_id,
            environment_id=environment_id,
            runner_module=runner_module,
            instance_type=instance_type,
            instance_count=requested_instances,
            tier=tier,
            identity_resource_id=identity_resource_id,
            max_runtime_seconds=max_runtime_seconds,
            manifest_uri=manifest_uri,
            input_uris=input_uris,
            output_uri=output_uri,
            tags={
                "lodge_run_id": str(parsed),
                "lodge_model_id": str(model_id),
                "lodge_project_id": str(project_id),
                "lodge_runner_kind": runner_kind,
                "lodge_accelerator": "gpu" if gpu_count_per_instance else "cpu",
            },
        )
        provider_job_id = _job_name(parsed)
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, parsed, token)
            if run is None:
                return
            run.provider_job_id = provider_job_id
            run.phase = "azure_job_submission_started"
            run.progress = {
                "message": "Submitting deterministic Azure ML job",
                "percent": 8,
            }
            session.add(run)
            commit_run(session)
        provider_submission_started = True
        provider_state = client.create_job(provider_job_id, payload)
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, parsed, token)
            if run is None or run.status in TERMINAL_RUN_STATUSES:
                return
            run.provider_state = {
                "quota_preflight": quota_snapshot,
                "job": provider_state,
            }
            run.status = ModelRunStatus.RUNNING.value
            run.phase = "azure_job_submitted"
            run.started_at = utcnow()
            run.progress = {"message": "Azure ML compute provisioning", "percent": 10}
            schedule_successor(
                session, RUN_LIFECYCLE_LANE, run, settings.model_azure_poll_interval_seconds
            )
            session.add(run)
            commit_run(session)
    except Interrupt as exc:
        handoff_interrupted_submission(parsed, token, exc)
        raise
    except Exception as exc:
        logger.exception("Failed to submit model run %s", parsed)
        if provider_submission_started and _ambiguous_create_error(exc):
            retry_reconciliation(parsed, token, exc)
        else:
            error_code = (
                "azure_submission_rejected"
                if provider_submission_started
                else "azure_submission_failed"
            )
            fail_run(
                parsed,
                token,
                error_code,
                exc,
                provider_not_created=provider_submission_started,
            )


@dramatiq.actor(
    queue_name="modeling",
    max_retries=0,
    time_limit=120_000,
    notify_shutdown=True,
)
@_with_model_run_branch
def reconcile_model_run(run_id: str, claim_token: str | None = None) -> None:
    """Poll provider state, record telemetry, and converge cancellation.

    Only a lifecycle claim dispatches this actor; a delivery without the run's
    current token returns without calling Azure.
    """

    parsed = _parse_run_id(run_id)
    if parsed is None:
        return
    token = begin_attempt(
        runtime.get_session,
        RUN_LIFECYCLE_LANE,
        parsed,
        claim_token,
        lease_seconds=execution_lease_seconds(reconcile_model_run),
    )
    if token is None:
        return
    if is_self_hosted_run(parsed):
        reconcile_self_hosted_run(parsed, token)
        return
    try:
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, parsed, token)
            if run is None:
                return
            stored_job_id = run.provider_job_id
            cancel_requested = run.cancel_requested_at is not None
        recovered_provider_identity = stored_job_id is None
        provider_job_id = stored_job_id or _job_name(parsed)
        if recovered_provider_identity:
            with runtime.get_session() as session:
                run = owned(session, RUN_LIFECYCLE_LANE, parsed, token)
                if run is None:
                    return
                run.provider_job_id = provider_job_id
                run.phase = "provider_identity_recovered"
                run.progress = {
                    **run.progress,
                    "message": "Recovering deterministic Azure ML job",
                }
                session.add(run)
                commit_run(session)
        client = _client()
        if cancel_requested and recovered_provider_identity:
            try:
                provider_state = client.get_job(provider_job_id)
            except AzureMLRequestError as exc:
                if exc.status_code == 404:
                    cancel_absent_provider_run(parsed, token)
                    return
                raise
        else:
            provider_state = None
        if cancel_requested:
            client.cancel_job(provider_job_id)
        if provider_state is None:
            provider_state = client.get_job(provider_job_id)
        provider_status = azure_status(provider_state)
        now = utcnow()
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, parsed, token)
            if run is None or run.status in TERMINAL_RUN_STATUSES:
                return
            profile = session.get(ModelComputeProfile, run.compute_profile_id)
            if profile is None:
                raise RuntimeError("compute profile disappeared during reconciliation")
            cost_estimate = estimated_cost(run, profile, now)
            run.accrued_cost_microusd = cost_estimate
            sample_bucket = int(now.timestamp()) // max(
                1, settings.model_azure_poll_interval_seconds
            )
            sample_id = f"{provider_status}:{sample_bucket}"
            sample = ModelRunTelemetrySample(
                tenant_id=run.tenant_id,
                run_id=run.id,
                project_branch_id=run.project_branch_id,
                provider_sample_id=sample_id,
                observed_at=now,
                provider_status=provider_status,
                instance_count=(
                    run.requested_instances if provider_status not in _TERMINAL_AZURE_STATUS else 0
                ),
                billed_cost_microusd=None,
                metrics={
                    "rate_card_cost_estimate_microusd": cost_estimate,
                    "provider_state": provider_state,
                },
            )
            session.add(sample)
            run.provider_state = provider_state
            run.progress = {
                "message": f"Azure ML status: {provider_status}",
                "percent": 95 if provider_status in _TERMINAL_AZURE_STATUS else 20,
                "rate_card_cost_estimate_microusd": cost_estimate,
            }
            if run.started_at is None:
                run.started_at = now
            if provider_status not in _TERMINAL_AZURE_STATUS:
                run.status = ModelRunStatus.RUNNING.value
                run.phase = "provider_running"
                schedule_successor(
                    session, RUN_LIFECYCLE_LANE, run, settings.model_azure_poll_interval_seconds
                )
            if provider_status in _TERMINAL_AZURE_STATUS:
                release(RUN_LIFECYCLE_LANE, run, None)
                run.completed_at = now
                run.cost_reconciliation_status = "pending"
                run.cost_next_attempt_at = first_attempt_at(now)
                if provider_status in _SUCCESS_AZURE_STATUS:
                    try:
                        with (
                            project_storage_scope(run.tenant_id, run.project_id),
                            selected_branch_scope(run.project_branch_id),
                        ):
                            finalize_succeeded_run(
                                session,
                                run=run,
                                staging=azure_ml_staging_backend(settings),
                            )
                    except DETERMINISTIC_FINALIZATION_ERRORS as exc:
                        raise ModelFinalizationFailed(exc) from exc
                    run.status = ModelRunStatus.SUCCEEDED.value
                    run.phase = "provider_completed"
                    run.progress["percent"] = 100
                elif provider_status in _CANCELLED_AZURE_STATUS:
                    run.status = ModelRunStatus.CANCELLED.value
                    run.phase = "cancelled"
                else:
                    run.status = ModelRunStatus.FAILED.value
                    run.phase = "provider_failed"
                    run.terminal_error_code = "azure_job_failed"
                    run.terminal_error_message = f"Azure ML job ended with {provider_status}"
            session.add(run)
            commit_run(session)
    except Interrupt as exc:
        handoff_interrupted_reconciliation(parsed, token, exc)
        raise
    except ModelFinalizationFailed as exc:
        logger.exception("Model run %s output cannot be finalized", parsed)
        fail_run(parsed, token, "model_finalization_failed", exc)
    except Exception as exc:
        logger.exception("Failed to reconcile model run %s", parsed)
        retry_reconciliation(parsed, token, exc)


def send_model_run_message(
    run_id: uuid.UUID, status: str | None, claim_token: str, *, delay_seconds: float = 0
) -> None:
    """Enqueue the one message a claim allows: submission while queued, else a status check."""

    actor = submit_model_run if status == ModelRunStatus.QUEUED.value else reconcile_model_run
    delay_ms = int(delay_seconds * 1000)
    actor.send_with_options(args=(str(run_id), claim_token), delay=delay_ms or None)


def dispatch_model_run(
    run_id: uuid.UUID, *, session_factory: Callable[[], Session] | None = None
) -> bool:
    """Dispatch a run now unless a message or attempt already holds it.

    Called right after a run is admitted or its cancellation is requested, so
    the work does not wait for the next recovery sweep. False means another
    claim holds the run and will act on it. API callers pass their own sessions.
    """

    factory = session_factory or runtime.get_session
    with selected_branch_scope(run_branch_id(run_id, factory)), factory() as session:
        claim = claim_row(
            session,
            RUN_LIFECYCLE_LANE,
            run_id,
            now=utcnow(),
            lease_seconds=DISPATCH_LEASE_SECONDS,
        )
        if claim is None:
            return False
        send_model_run_message(run_id, claim.status, claim.token)
    return True


__all__ = [
    "dispatch_model_run",
    "reconcile_model_run",
    "send_model_run_message",
    "submit_model_run",
]
