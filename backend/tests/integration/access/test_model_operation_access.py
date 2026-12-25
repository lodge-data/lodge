"""Model decisions keep their input floor on property writeback and saved-run reads."""

import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.modeling import inference
from backend.modules.ontology.operations.authority import run_effect_scope
from backend.modules.ontology.operations.model_inference import _apply_result
from backend.modules.ontology.record_rendering import render_entity
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.integration.access.test_model_serving_access import _admit, _provider
from backend.tests.integration.access.test_model_serving_access import access_fixture as access_fixture
from backend.tests.integration.access.test_model_serving_access import iceberg_catalog as iceberg_catalog
from backend.tests.integration.access.test_model_serving_access import native_storage as native_storage
from backend.tests.integration.access.test_model_serving_access import storage as storage
from backend.tests.integration.access.test_model_serving_access import world as world
from backend.tests.support.model_serving_access import serving_case

pytestmark = pytest.mark.integration


@contextmanager
def operation_case(world, case):
    with Session(world.owner_engine) as owner:
        project = owner.get(Project, world.f.project)
        operational_facility_type(owner, project, name="decision_target")
        target = Entity(
            project_id=world.f.project,
            tenant_id=world.f.tenant,
            entity_type="decision_target",
            canonical_name="Decision target",
            properties={"observed_value": 42.5},
        )
        definition = OntologyOperationTypeDefinition(
            project_id=world.f.project,
            tenant_id=world.f.tenant,
            name="score",
            display_name="Score",
            target_entity_type="decision_target",
            execution_adapter="model_inference",
            adapter_config={
                "deployment_id": str(case.deployment),
                "output_mapping": {"model_decision": "prediction"},
            },
        )
        owner.add_all([target, definition])
        owner.flush()
        run = OntologyOperationRun(
            project_id=world.f.project,
            tenant_id=world.f.tenant,
            operation_type_id=definition.id,
            target_entity_id=target.id,
            proposed_by=uuid.UUID(case.user.user_id),
            approved_by=uuid.UUID(case.user.user_id),
            status="executing",
            result={"adapter": "model_inference"},
        )
        owner.add(run)
        owner.commit()
        ids = (run.id, target.id, definition.id)
    try:
        yield ids
    finally:
        with world.owner_engine.begin() as cleanup:
            for table, identity in zip(
                ("ontology_operation_runs", "ontology_operation_type_definitions", "entities"),
                (ids[0], ids[2], ids[1]),
                strict=True,
            ):
                cleanup.execute(text(f"DELETE FROM {table} WHERE id=:id"), {"id": identity})


def test_actual_prediction_writeback_protects_derived_property(world, monkeypatch):
    with serving_case(world, monkeypatch) as case, operation_case(world, case) as ids:
        run_id, target_id, type_id = ids
        _provider(monkeypatch, case)
        request_id = _admit(
            world,
            case,
            key=f"ontology-operation:{run_id}",
            operation_run_id=run_id,
            targets=[
                {
                    "asset_kind": "entity",
                    "asset_id": str(target_id),
                    "properties": ["model_decision"],
                }
            ],
        )
        with world.as_viewer() as reader:
            response = inference.execute_inference(request_id)
            run = reader.session.get(OntologyOperationRun, run_id)
            run.result = {**run.result, "inference_request_id": str(request_id)}
            target = reader.session.get(Entity, target_id)
            with run_effect_scope(reader.session, run):
                _apply_result(
                    reader.session,
                    run=run,
                    target=target,
                    response=response,
                    operation_type=reader.session.get(OntologyOperationTypeDefinition, type_id),
                )
            reader.session.commit()
            assert render_entity(reader.session, target)["properties"]["model_decision"] == (
                "Original protected score 10"
            )
        world.grant()
        with world.as_viewer() as reader:
            rendered = render_entity(reader.session, reader.session.get(Entity, target_id))
            assert rendered["properties"] == {"observed_value": 42.5}


@pytest.mark.parametrize("change_binding", [False, True])
def test_operation_http_cache_and_events_recheck_original_inputs(
    world, monkeypatch, client, change_binding
):
    from backend.api.auth import set_auth_provider
    from backend.core.auth.local import LocalAuthProvider
    from backend.core.db import session as sessions
    from backend.models.access.users import User
    from backend.tests.support.http_fixtures import _token_for

    def factory():
        return Session(world.engine)

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(sessions, "_control_session_factory", factory)
    set_auth_provider(LocalAuthProvider(session_factory=factory))
    with serving_case(world, monkeypatch) as case, operation_case(world, case) as ids:
        run_id, _, _ = ids
        _provider(monkeypatch, case)
        request_id = _admit(
            world, case, key=f"ontology-operation:{run_id}", operation_run_id=run_id
        )
        with world.as_viewer():
            response = inference.execute_inference(request_id)
        with Session(world.owner_engine) as owner:
            run = owner.get(OntologyOperationRun, run_id)
            run.status = "succeeded"
            # The mutable cache cannot be trusted to preserve its own source tag.
            run.result = {"prediction": response.predictions[0]}
            run.error = "Provider detail: Original protected score 10"
            owner.add(run)
            owner.commit()
            token = _token_for(owner.get(User, uuid.UUID(case.user.user_id)))
        headers = {"Authorization": f"Bearer {token}", "X-Tenant-Id": str(world.f.tenant)}
        url = f"/api/ontology/operation-runs?project_id={world.f.project}"
        allowed = client.get(url, headers=headers)
        assert allowed.status_code == 200, allowed.text
        assert "Original protected score 10" in allowed.text
        if change_binding:
            with world.owner_engine.begin() as connection:
                connection.execute(
                    text(
                        "UPDATE model_inference_requests SET idempotency_key='changed' WHERE id=:id"
                    ),
                    {"id": request_id},
                )
        world.grant()
        denied = client.get(url, headers=headers)
        assert denied.status_code == 200, denied.text
        assert "Original protected score 10" not in denied.text
        read = next(row for row in denied.json() if row["id"] == str(run_id))
        assert read["result"] == {} and read["parameters_withheld"]
        events = client.get(f"/api/ontology/operation-runs/{run_id}/events", headers=headers)
        assert events.status_code == 404, events.text
