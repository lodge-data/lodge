"""Settings for model training, batch runs, self-hosted runners, and live inference."""

from __future__ import annotations

import re
import uuid

from pydantic import BaseModel, Field, field_validator

#: Azure Container Apps Job names: 2-32 lowercase letters, digits, and hyphens.
ACA_JOB_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9-]{0,30}[a-z0-9]$")


class ModelingSettings(BaseModel):
    """Azure ML jobs and Azure Container Apps serving configuration."""

    model_azure_subscription_id: str = ""
    model_azure_resource_group: str = ""
    model_azure_workspace: str = ""
    model_azure_api_version: str = "2025-12-01"
    model_azure_job_identity_resource_id: str = ""
    model_azure_poll_interval_seconds: int = 20
    #: Longest delay between failed Azure status checks of a run or deployment;
    #: the delay starts at the lane's poll interval and doubles per failure.
    model_azure_reconcile_max_backoff_seconds: int = 300
    #: Consecutive failed Azure ML status checks before a run ends ``failed``.
    model_azure_reconcile_max_failures: int = 30
    model_azure_cost_api_version: str = "2025-03-01"
    model_azure_cost_initial_delay_seconds: int = 86_400
    model_azure_cost_retry_seconds: int = 21_600
    model_azure_cost_max_wait_seconds: int = 604_800
    #: First delay after a failed cost query; doubles per consecutive failure up
    #: to ``model_azure_cost_retry_seconds``.
    model_azure_cost_error_retry_seconds: int = 300
    #: Consecutive failed cost queries before reconciliation ends as ``error``.
    model_azure_cost_max_failures: int = 8
    model_azure_staging_account_url: str = ""
    model_azure_staging_container: str = ""
    model_azure_staging_datastore: str = ""
    model_azure_staging_connection_string: str = ""

    #: Self-hosted runners. A claim is leased for this long and each heartbeat
    #: renews it; a run whose lease lapses fails as ``runner_lost``.
    model_runner_lease_seconds: int = 90
    model_runner_heartbeat_interval_seconds: int = 15
    #: A runner that checked in within this window counts as online.
    model_runner_online_window_seconds: int = 120
    #: Cadence of the lifecycle check on a self-hosted run (lease, cancel, result).
    model_runner_poll_interval_seconds: int = 15
    #: How long an admitted run may wait for a runner before it fails.
    model_runner_claim_timeout_seconds: int = 86_400
    #: Past its max runtime, how long a run may still report before it fails.
    model_runner_runtime_grace_seconds: int = 300
    #: Largest output file a runner may upload (nginx admits 50 MiB bodies on /api/).
    model_runner_max_output_bytes: int = 50 * 1024 * 1024
    #: Download capabilities live for the run's max runtime plus this margin,
    #: never longer than the cap.
    model_runner_capability_margin_seconds: int = 3_600
    model_runner_capability_max_seconds: int = 86_400
    #: Registered runner id -> manually triggered Azure Container Apps Job that
    #: carries that runner's token, as JSON in ``LODGE_MODEL_RUNNER_ACA_JOBS``.
    #: A run waiting for a label of an enabled mapped runner of its own tenant
    #: starts one execution of that Job, which claims the run as an ephemeral
    #: runner. The Job lives in ``model_azure_subscription_id`` /
    #: ``model_azure_resource_group``. Empty: runs wait for a runner as before.
    model_runner_aca_jobs: dict[str, str] = Field(default_factory=dict)
    #: Uploaded model code bundles: compressed size, and total extracted size.
    #: Registration, draft starts and builds read the bundle in a model bundle
    #: job on the worker, never inside a request. The compressed cap is bounded
    #: by worker temporary disk: a job spools at most one bundle, and a general
    #: worker execution has 8 GiB of ephemeral storage.
    model_bundle_max_bytes: int = 4 * 1024 * 1024 * 1024
    model_bundle_max_extracted_bytes: int = 8 * 1024 * 1024 * 1024

    model_serving_azure_environment_resource_id: str = ""
    model_serving_azure_gpu_environment_resource_id: str = ""
    model_serving_azure_registry_server: str = ""
    model_serving_azure_image: str = ""
    model_serving_azure_m2_image: str = ""
    model_serving_azure_m1_image: str = ""
    model_serving_azure_m3_image: str = ""
    model_serving_azure_identity_resource_id: str = ""
    model_serving_azure_identity_client_id: str = ""
    model_serving_azure_api_version: str = "2025-07-01"
    model_serving_auth_client_id: str = ""
    model_serving_auth_audience: str = ""
    model_serving_auth_tenant_id: str = ""
    model_serving_auth_allowed_principal_ids: str = ""
    model_serving_poll_interval_seconds: int = 10
    model_serving_reconcile_max_failures: int = 5
    #: Consecutive failed or unfinished Container App deletions before a stop
    #: ends ``failed`` with the error on the deployment.
    model_serving_stop_max_failures: int = 20
    #: Micro-USD of provider spend that counts as one vCPU-hour unit of compute
    #: (``backend.modules.metering.compute_units``). A deployment that bills
    #: tenants sets its own rate; every API and worker process must share it.
    compute_unit_rate_microusd: int = Field(default=100_000, gt=0)
    # Serving rates used to estimate and cap a deployment's spend until the
    # provider's actuals reconcile. The defaults follow from the unit rate
    # above; set them to what your provider charges.
    model_serving_cpu_rate_microusd_per_vcpu_second: int = 22
    model_serving_memory_rate_microusd_per_gib_second: int = 3
    model_serving_m3_rate_microusd_per_gpu_second: int = 68
    model_serving_rate_source: str = "configured"

    @field_validator("model_runner_aca_jobs")
    @classmethod
    def _validate_runner_aca_jobs(cls, value: dict[str, str]) -> dict[str, str]:
        normalized: dict[str, str] = {}
        for runner_id, job_name in value.items():
            try:
                key = str(uuid.UUID(runner_id))
            except ValueError as exc:
                raise ValueError(
                    f"invalid runner id {runner_id!r} in model_runner_aca_jobs"
                ) from exc
            if not ACA_JOB_NAME_PATTERN.fullmatch(job_name):
                raise ValueError(f"invalid Container Apps Job name {job_name!r} for {runner_id}")
            normalized[key] = job_name
        return normalized


__all__ = ["ACA_JOB_NAME_PATTERN", "ModelingSettings"]
