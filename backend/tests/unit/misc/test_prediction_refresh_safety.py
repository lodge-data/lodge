"""Scheduled refresh must not project predictions around pipeline guards."""

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    plan_project_tabular_materialization_refresh,
    refresh_stale_tabular_materializations,
)
from backend.tests.support.model_inference_fixtures import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor
from backend.tests.unit.tabular.test_tabular_materialization_freshness import _seed_stale_mapping


@pytest.mark.parametrize("prediction_marker", ["template_mapping_id", "prediction_input"])
@pytest.mark.parametrize("never_run", [False, True])
def test_scheduled_refresh_excludes_model_outputs_but_keeps_normal_tables(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
    never_run: bool,
    prediction_marker: str,
) -> None:
    prediction = _seed_stale_mapping(db_session, project, name="Prediction")
    ordinary = _seed_stale_mapping(db_session, project, name="Ordinary")
    templated = _seed_stale_mapping(db_session, project, name="Templated")
    templated["mapping"].mapping_config = {
        **templated["mapping"].mapping_config,
        prediction_marker: "prediction-evidence",
    }
    db_session.add(templated["mapping"])
    if never_run:
        db_session.delete(prediction["run"])
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    version = db_session.get(ModelVersion, deployment.model_version_id)
    training = db_session.get(ModelRun, version.training_run_id)
    run = ModelRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=deployment.model_id,
        run_kind="batch_predict",
        status="succeeded",
        phase="completed",
        compute_profile_id=training.compute_profile_id,
        max_runtime_seconds=3600,
        provider="azure_ml_serverless",
        input_bindings=[],
        run_spec={},
        input_manifest_key="test/input.json",
        input_manifest_sha256="a" * 64,
        output_prefix="test/output",
        output_datatable_id=prediction["datatable"].id,
        reserved_cost_microusd=1,
        requested_by=admin_user.id,
        admitted_at=datetime.now(timezone.utc),
    )
    db_session.add(run)
    db_session.commit()

    plan = plan_project_tabular_materialization_refresh(db_session, project=project)
    assert plan["target_mapping_ids"] == [str(ordinary["mapping"].id)]
    assert set(plan["prediction_mapping_ids_not_auto_refreshed"]) == {
        str(prediction["mapping"].id),
        str(templated["mapping"].id),
    }

    # Exercise the scheduler entry point, not only its planner. An attempted
    # projection of the prediction table would call this function and fail.
    queued = []
    from backend.modules.ontology.tabular_mapping.materialization import freshness

    real_enqueue = freshness.enqueue_materialization_run

    def record_enqueue(session, **kwargs):
        queued.append(kwargs["datatable"].id)
        return real_enqueue(session, **kwargs)

    monkeypatch.setattr(freshness, "enqueue_materialization_run", record_enqueue)
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        lambda *_args: None,
    )
    refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)
    assert queued == [ordinary["datatable"].id]


def test_refresh_rechecks_a_mapping_that_changed_after_planning(
    db_session: Session, project: Project, monkeypatch
) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import freshness

    fixture = _seed_stale_mapping(db_session, project, name="Changed")
    mapping = fixture["mapping"]
    mapping.mapping_config = {**mapping.mapping_config, "template_mapping_id": "template"}
    db_session.add(mapping)
    db_session.commit()
    monkeypatch.setattr(
        freshness,
        "plan_project_tabular_materialization_refresh",
        lambda *_args, **_kwargs: {"target_mapping_ids": [str(mapping.id)], "details": []},
    )
    monkeypatch.setattr(
        freshness, "enqueue_materialization_run", lambda *_args, **_kwargs: pytest.fail("queued")
    )

    result = refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)
    assert result["queued_mappings"] == 0
    assert result["needs_operator_mappings"] == 1
    assert result["mappings"][0]["reason"] == "model_prediction_requires_explicit_run"


def test_refresh_waits_for_stale_prediction_dependencies(
    db_session: Session, project: Project
) -> None:
    prediction = _seed_stale_mapping(db_session, project, name="PredictionTarget")
    dependent = _seed_stale_mapping(db_session, project, name="Dependent")
    downstream = _seed_stale_mapping(db_session, project, name="Downstream")
    independent = _seed_stale_mapping(db_session, project, name="Independent")
    prediction["mapping"].mapping_config = {
        **prediction["mapping"].mapping_config,
        "prediction_input": "video:test",
    }
    for source, target in ((dependent, prediction), (downstream, dependent)):
        source["mapping"].mapping_config = {
            **source["mapping"].mapping_config,
            "relationship_mappings": [{"target_mapping_id": str(target["mapping"].id)}],
        }
    db_session.add_all([prediction["mapping"], dependent["mapping"], downstream["mapping"]])
    db_session.commit()

    plan = plan_project_tabular_materialization_refresh(db_session, project=project)
    assert plan["target_mapping_ids"] == [str(independent["mapping"].id)]
    assert set(plan["dependent_mapping_ids_waiting_for_prediction"]) == {
        str(dependent["mapping"].id),
        str(downstream["mapping"].id),
    }

    # A currently fresh intermediate must not break the dependency chain.
    dependent["run"].source_transaction_id = dependent["live_tx"].id
    db_session.add(dependent["run"])
    db_session.commit()
    plan = plan_project_tabular_materialization_refresh(db_session, project=project)
    assert plan["target_mapping_ids"] == [str(independent["mapping"].id)]
    assert plan["dependent_mapping_ids_waiting_for_prediction"] == [
        str(downstream["mapping"].id)
    ]
