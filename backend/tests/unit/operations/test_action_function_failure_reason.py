"""A person who approves an action is told why its function stopped."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.automation import Function
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.tests.unit.operations.test_operation_run_lineage_edges import (
    _create_scoring_operation,
    _seed_graph,
)

pytestmark = pytest.mark.unit

REASON = (
    "user code raised an exception: ValueError\n  at line 3 in run: raise ValueError('No route')"
)


def test_a_stopped_function_answers_with_its_reason(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    study, _parameter, _relationship = _seed_graph(db_session, project)
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Reroute",
        source_code='def run(context):\n    return {"outputs": []}\n',
    )
    db_session.add(function)
    db_session.flush()
    operation = _create_scoring_operation(db_session, project, admin_user, function)
    db_session.commit()

    def refuse(*_args, **_kwargs):
        raise ManagedPipelineValidationError(REASON)

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source", refuse
    )
    created = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": str(operation.id),
            "target_entity_id": str(study.id),
            "parameters": {},
        },
    )
    assert created.status_code in (200, 201), created.text
    run_id = created.json()["id"]

    response = admin_client.post(f"/api/ontology/operation-runs/{run_id}/execute")

    assert response.status_code == 409, response.text
    assert "nothing changed" in response.json()["detail"]
    assert "No route" in response.json()["detail"]
    db_session.expire_all()
    run = db_session.get(OntologyOperationRun, created.json()["id"])
    assert run is not None and run.status == "failed"
    assert "No route" in (run.error or "")
