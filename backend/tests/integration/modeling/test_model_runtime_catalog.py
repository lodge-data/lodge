from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelComputePolicy,
    ModelComputeProfile,
)
from backend.models.modeling.runtime_preferences import ModelRuntimePreference
from backend.models.projects.projects import Project
from backend.modules.modeling.compute_admission import admit_compute
from backend.modules.modeling.contracts import ModelInputBinding, ModelRunCreate
from backend.modules.modeling.runtime_resolution import (
    resolve_compute_profile,
    resolve_runtime_defaults,
    set_runtime_defaults,
)

pytestmark = pytest.mark.integration


def _model(project: Project, actor: User) -> ModelAsset:
    return ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="runtime-default-model",
        task_type="classification",
        target_column="label",
        input_schema={"columns": []},
        output_schema={"columns": []},
        training_spec={},
        release_policy={},
        created_by=actor.id,
        updated_by=actor.id,
    )


def _profile(project: Project, actor: User, name: str) -> ModelComputeProfile:
    return ModelComputeProfile(
        tenant_id=project.tenant_id,
        name=name,
        display_name=name,
        region="eastus",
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
        enabled=True,
        created_by=actor.id,
    )


def _policy(
    project: Project,
    actor: User,
    profiles: list[ModelComputeProfile],
) -> ModelComputePolicy:
    return ModelComputePolicy(
        tenant_id=project.tenant_id,
        project_id=project.id,
        monthly_budget_microusd=100_000_000,
        per_run_limit_microusd=10_000_000,
        max_concurrent_runs=4,
        max_concurrent_gpu_runs=1,
        allowed_profile_ids=[str(profile.id) for profile in profiles],
        allowed_regions=["eastus"],
        updated_by=actor.id,
    )


def test_runtime_defaults_inherit_and_explicit_override_wins(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    inherited = _profile(project, admin_user, "project-default")
    overridden = _profile(project, admin_user, "run-override")
    model = _model(project, admin_user)
    db_session.add_all([inherited, overridden, model])
    db_session.flush()
    db_session.add(_policy(project, admin_user, [inherited, overridden]))
    db_session.flush()

    set_runtime_defaults(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=None,
        compute_profile_id=inherited.id,
        serving_profile_id=None,
        actor_id=admin_user.id,
    )

    defaults = resolve_runtime_defaults(db_session, model=model)
    assert defaults.compute_profile_id == inherited.id
    assert defaults.compute_scope == "project"
    assert (
        resolve_compute_profile(db_session, model=model, override=overridden.id).source
        == "override"
    )

    admission = admit_compute(
        db_session,
        model=model,
        body=ModelRunCreate(
            run_kind="train",
            max_runtime_seconds=3600,
            inputs=[
                ModelInputBinding(
                    role="train",
                    table_id=uuid.uuid4(),
                    transaction_id=uuid.uuid4(),
                )
            ],
        ),
    )
    assert admission.profile.id == inherited.id
    assert admission.selection_source == "project"


def test_disabled_runtime_preference_is_reenabled_in_place(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    profile = _profile(project, admin_user, "re-enabled")
    model = _model(project, admin_user)
    db_session.add_all([profile, model])
    db_session.flush()
    db_session.add(_policy(project, admin_user, [profile]))
    db_session.flush()
    preference = set_runtime_defaults(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model.id,
        compute_profile_id=profile.id,
        serving_profile_id=None,
        actor_id=admin_user.id,
    )
    preference.enabled = False
    db_session.add(preference)
    db_session.flush()

    restored = set_runtime_defaults(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model.id,
        compute_profile_id=profile.id,
        serving_profile_id=None,
        actor_id=admin_user.id,
    )

    assert restored.id == preference.id
    assert restored.enabled is True
    assert len(db_session.exec(select(ModelRuntimePreference)).all()) == 1


def test_project_default_rejects_profile_outside_policy(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    allowed = _profile(project, admin_user, "allowed")
    forbidden = _profile(project, admin_user, "forbidden")
    db_session.add_all([allowed, forbidden])
    db_session.flush()
    db_session.add(_policy(project, admin_user, [allowed]))
    db_session.flush()

    with pytest.raises(ValueError, match="not allowed"):
        set_runtime_defaults(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            model_id=None,
            compute_profile_id=forbidden.id,
            serving_profile_id=None,
            actor_id=admin_user.id,
        )
