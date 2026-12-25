"""Real captured model versions and fresh serving admissions for access tests."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelVersion
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelServingProfile,
)
from backend.modules.modeling import inference
from backend.modules.modeling.serving_intents import register_intent
from backend.modules.modeling.snapshot_access import capture_version, require_version
from backend.tests.integration.access.test_model_snapshot_access import model_case

_ROLE_POLICIES = {
    "entity_encoder": {"enabled": True},
    "resolution_scorer": {
        "enabled": True,
        "served_model_id": "m3-test",
        "render_version": 7,
        "channel": "production",
    },
}
_ROLE_RUNTIMES = {"entity_encoder": "lodge_m2_encoder", "resolution_scorer": "lodge_m3_resolver"}


@contextmanager
def serving_case(
    world, monkeypatch, *, managed=False, retain_training_source=False, role="entity_encoder"
):
    w = world
    w.grant(w.f.first, w.f.second)
    monkeypatch.setattr(
        inference.db_session_runtime,
        "get_session",
        lambda: Session(w.engine if get_access_principal() else w.owner_engine),
    )
    monkeypatch.setattr("backend.workers.runtime.get_session", lambda: Session(w.engine))
    monkeypatch.setattr(
        inference,
        "AzureModelInferenceConfig",
        SimpleNamespace(from_settings=lambda _: object()),
    )
    with model_case(
        w,
        monkeypatch,
        run_kind="train",
        task_type="classification",
        input_role="train",
        target_column="score",
    ) as case:
        with w.as_viewer() as reader:
            if managed:
                model = reader.session.get(ModelAsset, case.model)
                model.training_spec = {"kind": "lodge_managed_import"}
                model.release_policy = {role: _ROLE_POLICIES[role]}
                reader.session.add(model)
            version = ModelVersion(
                tenant_id=w.f.tenant,
                project_id=w.f.project,
                model_id=case.model,
                version=1,
                state="approved",
                runtime_kind="approved_custom" if managed else "builtin_tabular",
                source_kind="training_run",
                training_run_id=case.run,
                artifact_key="model.joblib",
                artifact_sha256="a" * 64,
                artifact_size_bytes=1,
                manifest_key="result.json",
                manifest_sha256="b" * 64,
                environment_lock_key="environment.json",
                environment_lock_sha256="c" * 64,
                input_schema={},
                output_schema={},
                metrics_summary={},
                training_summary={},
                created_by=uuid.UUID(case.user.user_id),
            )
            if managed:
                from backend.tests.support.managed_model_fixtures import prepare_managed_version

                parent = None
                if retain_training_source:
                    parent = ModelVersion(
                        **{
                            **version.model_dump(),
                            "id": uuid.uuid4(),
                            "runtime_kind": "builtin_tabular",
                        }
                    )
                    reader.session.add(parent)
                    reader.session.flush()
                    capture_version(reader.session, parent)
                    reader.session.commit()
                    version.version = parent.version + 1
                prepare_managed_version(model, version)
                if parent is not None:
                    version.training_summary = {
                        **version.training_summary,
                        "bundle": {"base_version_id": str(parent.id)},
                    }
                reader.session.add(model)
            reader.session.add(version)
            reader.session.flush()
            capture_version(
                reader.session,
                version,
                parents=[{"kind": "run", "id": str(case.run)}] if retain_training_source else (),
            )
            if retain_training_source:
                assert require_version(reader.session, version)["input_runs"] == [str(case.run)]
            reader.session.commit()
            version_id = version.id
        with Session(w.owner_engine) as owner:
            release = ModelRelease(
                tenant_id=w.f.tenant,
                project_id=w.f.project,
                model_id=case.model,
                model_version_id=version_id,
                channel="production",
                released_by=uuid.UUID(case.user.user_id),
                released_at=utcnow(),
            )
            profile = ModelServingProfile(
                tenant_id=w.f.tenant,
                name=f"serving-{uuid.uuid4()}",
                display_name="Serving",
                region="centralus",
                runtime_kind=_ROLE_RUNTIMES[role] if managed else "builtin_tabular",
                cpu_millicores=500,
                memory_mib=1024,
                max_replicas=2,
                concurrent_requests=4,
                request_timeout_seconds=30,
                max_request_rows=100,
                max_request_bytes=100_000,
                cpu_rate_microusd_per_second=10,
                memory_gib_rate_microusd_per_second=5,
                created_by=uuid.UUID(case.user.user_id),
            )
            owner.add_all([release, profile])
            owner.flush()
            policy = ModelInferencePolicy(
                tenant_id=w.f.tenant,
                project_id=w.f.project,
                monthly_budget_microusd=1_000_000,
                per_request_limit_microusd=10_000,
                max_active_deployments=2,
                max_concurrent_requests=2,
                max_requests_per_minute=120,
                max_requests_per_day=100,
                allowed_profile_ids=[str(profile.id)],
                allowed_regions=["centralus"],
                updated_by=uuid.UUID(case.user.user_id),
            )
            owner.add(policy)
            owner.flush()
            release_id, profile_id, policy_id = release.id, profile.id, policy.id
            owner.commit()
        try:
            with w.as_viewer() as reader:
                deployment = ModelDeployment(
                    tenant_id=w.f.tenant,
                    project_id=w.f.project,
                    model_id=case.model,
                    model_version_id=version_id,
                    model_release_id=release_id,
                    serving_profile_id=profile_id,
                    inference_policy_id=policy_id,
                    channel="production",
                    status="ready",
                    phase="ready_scale_to_zero",
                    provider_app_name=f"lodge-md-{uuid.uuid4().hex[:20]}",
                    provider_fqdn="model.azurecontainerapps.io",
                    region="centralus",
                    min_replicas=0,
                    max_replicas=2,
                    serving_manifest_key="serving.json",
                    serving_manifest_sha256="d" * 64,
                    requested_by=uuid.UUID(case.user.user_id),
                )
                reader.session.add(deployment)
                reader.session.flush()
                register_intent(reader.session, deployment)
                reader.session.commit()
                deployment_id = deployment.id
            yield SimpleNamespace(
                deployment=deployment_id, version=version_id, model=case.model, user=case.user
            )
        finally:
            with w.owner_engine.begin() as cleanup:
                from sqlalchemy import text

                cleanup.execute(
                    text(
                        "DELETE FROM asset_edges WHERE upstream_id=:id OR downstream_id=:id "
                        "OR edge_metadata->>'model_run_id' IN "
                        "(SELECT id::text FROM model_runs WHERE model_id=:id)"
                    ),
                    {"id": case.model},
                )
                for table in ("model_inference_requests", "model_deployments", "model_releases"):
                    cleanup.execute(
                        text(f"DELETE FROM {table} WHERE model_id=:id"), {"id": case.model}
                    )
                cleanup.execute(
                    text("DELETE FROM model_inference_policies WHERE id=:id"), {"id": policy_id}
                )
                cleanup.execute(
                    text("DELETE FROM model_serving_profiles WHERE id=:id"), {"id": profile_id}
                )
