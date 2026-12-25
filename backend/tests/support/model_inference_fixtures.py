"""Real captured inputs and signed serving admissions for model regression fixtures."""

from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.config import settings
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    principal_scope,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.security.sql_safety import quote_ident
from backend.core.tables.ingestion.column_schema import build_schema_snapshot
from backend.core.tables.transactions import commit_snapshot
from backend.models.access.users import User
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelComputeProfile,
    ModelRelease,
    ModelRun,
    ModelVersion,
)
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelServingProfile,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.modeling.serving_intents import register_intent
from backend.modules.modeling.snapshot_access import capture_version, register_run
from backend.modules.modeling.snapshot_inputs import prepare_run_inputs
from backend.tests.support.test_database import RUNTIME_ROLE
from backend.workers import access_context


@pytest.fixture(autouse=True)
def model_actor(db_session, project, admin_user, monkeypatch, tmp_path):
    """Use an actual person, and preserve the savepoint-shared runtime connection."""

    @contextmanager
    def reader_session():
        # A system finalizer and its governed reader share the fixture's outer
        # savepoint; only the nested person reader assumes the runtime role.
        previous = db_session.scalar(text("SELECT current_setting('role')"))
        governed = get_access_principal() is not None
        if governed:
            db_session.execute(text(f"SET LOCAL ROLE {quote_ident(RUNTIME_ROLE)}"))
        try:
            yield db_session
        finally:
            if governed:
                role = "NONE" if previous == "none" else quote_ident(previous)
                db_session.execute(text(f"SET LOCAL ROLE {role}"))

    monkeypatch.setattr("backend.workers.runtime.get_session", reader_session)
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path / "model-inputs"))
    with principal_scope(AccessPrincipal("user", str(admin_user.id))):
        yield


def _seed_ready_deployment(
    session: Session,
    *,
    project: Project,
    actor: User,
    max_requests_per_minute: int = 120,
    max_concurrent_requests: int = 2,
    runtime_kind: str = "builtin_tabular",
    training_spec: dict | None = None,
    release_policy: dict | None = None,
    max_request_rows: int = 100,
    version_overrides: dict | None = None,
) -> ModelDeployment:
    compute_profile = ModelComputeProfile(
        tenant_id=project.tenant_id,
        name=f"training-{uuid.uuid4()}",
        display_name="Training",
        region="centralus",
        instance_type="Standard_D4s_v5",
        quota_name="standardDSv5Family",
        cores_per_instance=4,
        max_instances=1,
        max_runtime_seconds=3600,
        hourly_rate_microusd=1_000_000,
        environment_id="azureml:environment:1",
        code_id="azureml:code:1",
        created_by=actor.id,
    )
    model = ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"inference-{uuid.uuid4()}",
        task_type="classification",
        target_column="label",
        input_schema={"columns": [{"name": "value", "dtype": "float64"}]},
        output_schema={"columns": [{"name": "prediction", "dtype": "string"}]},
        training_spec=training_spec or {},
        release_policy=release_policy or {},
        created_by=actor.id,
        updated_by=actor.id,
    )
    session.add_all([compute_profile, model])
    session.flush()
    frame = pd.DataFrame({"value": [1.0], "label": ["public"]})
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Public model input",
        pg_table_name=f"data_{uuid.uuid4().hex}",
        columns=build_schema_snapshot(frame),
        row_count=0,
        storage_format="native",
    )
    session.add(table)
    session.flush()
    with tenant_scope(project.tenant_id):
        snapshot = commit_snapshot(
            session,
            datatable_id=table.id,
            df=frame,
            schema_snapshot=table.columns,
            idempotency_key="public-model-training-input",
        )
    run = ModelRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model.id,
        run_kind="train",
        status="queued",
        phase="admitted",
        progress={},
        compute_profile_id=compute_profile.id,
        requested_instances=1,
        max_runtime_seconds=3600,
        provider="azure_ml_serverless",
        input_bindings=[
            {
                "kind": "datatable",
                "role": "train",
                "table_id": str(table.id),
                "transaction_id": str(snapshot.transaction_id),
            }
        ],
        run_spec={},
        input_manifest_key="models/test/input.json",
        input_manifest_sha256="a" * 64,
        output_prefix="models/test/output",
        reserved_cost_microusd=1,
        accrued_cost_microusd=1,
        actual_cost_microusd=1,
        cost_reconciliation_status="reconciled",
        requested_by=actor.id,
        admitted_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),
    )
    capture_test_run(session, run)
    run.status, run.phase = "succeeded", "completed"
    session.add(run)
    session.flush()
    version = ModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model.id,
        version=1,
        state="approved",
        runtime_kind=runtime_kind,
        source_kind="training_run",
        training_run_id=run.id,
        artifact_key="models/test/model.joblib",
        artifact_sha256="b" * 64,
        artifact_size_bytes=1,
        manifest_key="models/test/result.json",
        manifest_sha256="c" * 64,
        environment_lock_key="models/test/environment.json",
        environment_lock_sha256="d" * 64,
        input_schema=model.input_schema,
        output_schema=model.output_schema,
        metrics_summary={"accuracy": 1.0},
        created_by=actor.id,
        approved_by=actor.id,
        approved_at=datetime.now(timezone.utc),
    )
    for name, value in (version_overrides or {}).items():
        setattr(version, name, value)
    if (
        runtime_kind == "approved_custom"
        and model.training_spec.get("kind") == "lodge_managed_import"
    ):
        from backend.tests.support.managed_model_fixtures import prepare_managed_version

        prepare_managed_version(model, version)
        session.add(model)
    session.add(version)
    session.flush()
    capture_version(session, version)
    release = ModelRelease(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model.id,
        model_version_id=version.id,
        channel="production",
        released_by=actor.id,
        released_at=datetime.now(timezone.utc),
    )
    profile = ModelServingProfile(
        tenant_id=project.tenant_id,
        name=f"serving-{uuid.uuid4()}",
        display_name="Serving",
        region="centralus",
        runtime_kind=(
            "lodge_m3_resolver"
            if release_policy and release_policy.get("resolution_scorer", {}).get("enabled")
            else "lodge_m2_encoder"
            if runtime_kind == "approved_custom"
            else "builtin_tabular"
        ),
        cpu_millicores=500,
        memory_mib=1024,
        max_replicas=2,
        concurrent_requests=4,
        request_timeout_seconds=30,
        max_request_rows=max_request_rows,
        max_request_bytes=100_000,
        cpu_rate_microusd_per_second=10,
        memory_gib_rate_microusd_per_second=5,
        created_by=actor.id,
    )
    session.add_all([release, profile])
    session.flush()
    policy = ModelInferencePolicy(
        tenant_id=project.tenant_id,
        project_id=project.id,
        monthly_budget_microusd=1_000_000,
        per_request_limit_microusd=10_000,
        max_active_deployments=2,
        max_concurrent_requests=max_concurrent_requests,
        max_requests_per_minute=max_requests_per_minute,
        max_requests_per_day=100,
        allowed_profile_ids=[str(profile.id)],
        allowed_regions=["centralus"],
        updated_by=actor.id,
    )
    existing_policy = session.exec(
        select(ModelInferencePolicy).where(
            ModelInferencePolicy.project_id == project.id,
            ModelInferencePolicy.tenant_id == project.tenant_id,
        )
    ).one_or_none()
    if existing_policy is not None:
        policy = existing_policy
        policy.allowed_profile_ids = [*policy.allowed_profile_ids, str(profile.id)]
    session.add(policy)
    session.flush()
    deployment = ModelDeployment(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model.id,
        model_version_id=version.id,
        model_release_id=release.id,
        serving_profile_id=profile.id,
        inference_policy_id=policy.id,
        channel="production",
        status="ready",
        phase="ready_scale_to_zero",
        progress={},
        provider_app_name=f"lodge-md-{uuid.uuid4().hex[:20]}",
        provider_fqdn="model.azurecontainerapps.io",
        region="centralus",
        min_replicas=0,
        max_replicas=2,
        serving_manifest_key="models/test/serving.json",
        serving_manifest_sha256="e" * 64,
        requested_by=actor.id,
        provisioned_at=datetime.now(timezone.utc),
    )
    session.add(deployment)
    session.flush()
    register_intent(session, deployment)
    session.commit()
    return deployment


def capture_test_run(session: Session, run: ModelRun) -> None:
    """Stage a fresh admitted regression run through its actual worker boundary."""
    session.add(run)
    session.flush()
    register_run(session, run)
    run.status, run.phase = "provisioning", "staging_inputs"
    session.add(run)
    session.flush()
    with principal_scope(None), access_context.scheduler_access_scope():
        prepare_run_inputs(session, run)
