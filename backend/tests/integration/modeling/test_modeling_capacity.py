from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelComputePolicy,
    ModelComputeProfile,
    ModelRun,
)
from backend.models.projects.projects import Project
from backend.modules.modeling.capacity import ComputeCapacityUnavailable, read_compute_capacity
from backend.modules.modeling.compute_admission import ComputeAdmissionError, admit_compute
from backend.modules.modeling.contracts import ModelInputBinding, ModelRunCreate

pytestmark = pytest.mark.integration


def _profile(
    *,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    name: str,
    region: str = "EastUS",
    enabled: bool = True,
) -> ModelComputeProfile:
    return ModelComputeProfile(
        tenant_id=tenant_id,
        name=name,
        display_name=name.upper(),
        region=region,
        instance_type="Standard_D4s_v5",
        quota_name="standardDSv5Family",
        cores_per_instance=4,
        tier="standard",
        gpu_count_per_instance=0,
        max_instances=2,
        max_runtime_seconds=7200,
        hourly_rate_microusd=500_000,
        environment_id="azureml:environment@latest",
        code_id="azureml:code@latest",
        enabled=enabled,
        created_by=actor_id,
    )


def _run(
    *,
    model: ModelAsset,
    profile: ModelComputeProfile,
    actor_id: uuid.UUID,
    status: str,
    admitted_at: datetime,
    reserved: int,
    actual: int | None,
) -> ModelRun:
    run_id = uuid.uuid4()
    return ModelRun(
        id=run_id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=model.project_branch_id,
        model_id=model.id,
        run_kind="train",
        status=status,
        phase="admitted",
        progress={},
        compute_profile_id=profile.id,
        requested_instances=1,
        max_runtime_seconds=3600,
        provider="azure_ml_serverless",
        input_bindings=[],
        run_spec={},
        input_manifest_key=f"models/runs/{run_id}/input.json",
        input_manifest_sha256="a" * 64,
        output_prefix=f"models/runs/{run_id}/outputs",
        reserved_cost_microusd=reserved,
        accrued_cost_microusd=0,
        actual_cost_microusd=actual,
        cost_reconciliation_status="reconciled" if actual is not None else "reserved",
        requested_by=actor_id,
        admitted_at=admitted_at,
    )


def test_capacity_requires_an_enabled_policy(
    db_session: Session,
    project: Project,
) -> None:
    with pytest.raises(ComputeCapacityUnavailable):
        read_compute_capacity(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
        )


def test_compute_admission_enforces_model_runner_contract(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    profile = _profile(
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        name="builtin-only",
    )
    model = ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="custom-code-model",
        task_type="classification",
        target_column="label",
        input_schema={"columns": []},
        output_schema={"columns": []},
        training_spec={"mode": "code"},
        release_policy={},
        created_by=admin_user.id,
        updated_by=admin_user.id,
    )
    db_session.add_all([profile, model])
    db_session.flush()
    request = ModelRunCreate(
        run_kind="train",
        compute_profile_id=profile.id,
        max_runtime_seconds=3600,
        inputs=[
            ModelInputBinding(
                role="train",
                table_id=uuid.uuid4(),
                transaction_id=uuid.uuid4(),
            )
        ],
    )

    with pytest.raises(ComputeAdmissionError) as rejected:
        admit_compute(db_session, model=model, body=request)

    assert rejected.value.code == "runner_kind_mismatch"


def test_capacity_uses_project_policy_and_exact_committed_cost(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    allowed = _profile(
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        name="cpu-small",
    )
    disabled = _profile(
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        name="disabled",
        enabled=False,
    )
    db_session.add_all([allowed, disabled])
    db_session.flush()
    tenant_policy = ModelComputePolicy(
        tenant_id=project.tenant_id,
        project_id=None,
        monthly_budget_microusd=99_000_000,
        per_run_limit_microusd=10_000_000,
        max_concurrent_runs=10,
        max_concurrent_gpu_runs=0,
        allowed_profile_ids=[str(disabled.id)],
        allowed_regions=["eastus"],
        updated_by=admin_user.id,
    )
    project_policy = ModelComputePolicy(
        tenant_id=project.tenant_id,
        project_id=project.id,
        monthly_budget_microusd=10_000_000,
        per_run_limit_microusd=4_000_000,
        max_concurrent_runs=2,
        max_concurrent_gpu_runs=0,
        allowed_profile_ids=[str(allowed.id), str(disabled.id)],
        allowed_regions=["eastus"],
        updated_by=admin_user.id,
    )
    model = ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="capacity-model",
        task_type="classification",
        target_column="label",
        input_schema={"columns": []},
        output_schema={"columns": []},
        training_spec={},
        release_policy={},
        created_by=admin_user.id,
        updated_by=admin_user.id,
    )
    db_session.add_all([tenant_policy, project_policy, model])
    db_session.flush()
    now = datetime(2026, 8, 15, tzinfo=timezone.utc)
    db_session.add_all(
        [
            _run(
                model=model,
                profile=allowed,
                actor_id=admin_user.id,
                status="succeeded",
                admitted_at=now,
                reserved=3_000_000,
                actual=2_000_000,
            ),
            _run(
                model=model,
                profile=allowed,
                actor_id=admin_user.id,
                status="queued",
                admitted_at=now,
                reserved=3_000_000,
                actual=None,
            ),
        ]
    )
    db_session.flush()

    capacity = read_compute_capacity(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        now=now,
    )

    assert capacity.policy_id == project_policy.id
    assert capacity.policy_scope == "project"
    assert capacity.monthly_committed_microusd == 5_000_000
    assert capacity.monthly_remaining_microusd == 5_000_000
    assert capacity.active_runs == 1
    assert capacity.max_concurrent_runs == 2
    assert [profile.id for profile in capacity.profiles] == [allowed.id]
    assert capacity.profiles[0].capacity_check == "at_submission"
