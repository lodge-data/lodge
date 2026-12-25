"""Historical operation citations must not disclose an unreadable source."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import select

from backend.core.agent._source_refs import source_ref
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.operation_progress import OperationProgress
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.operations.agent_execution import fail_agent_run
from backend.tests.api.access.test_public_app_organization_access import _lodge
from backend.tests.api.operations.test_public_app_operational_runtime import _run, _task
from backend.tests.api.operations.test_public_app_operations import (
    app_actor as app_actor,
)
from backend.tests.api.operations.test_public_app_operations import (
    operational_project as operational_project,
)
from backend.tests.integration.access.test_operation_runs_access import _protect_property
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("detail", [True, False], ids=["detail", "list"])
@pytest.mark.parametrize("legacy", [False, True], ids=["canonical", "legacy"])
def test_public_run_withholds_historical_unreadable_source_evidence(
    publisher,
    visitor,
    db_session,
    operational_project,
    admin_user,
    app_actor,
    detail,
    legacy,
    tmp_path,
):
    _, link, _, headers = app_actor
    target = _task(db_session, operational_project, "Public review task")
    secret = _task(db_session, operational_project, "Private acquisition source sentinel")
    dimension = define_dimension(db_session, operational_project, "source_access", ["staff"])
    restrict_entity(db_session, dimension, secret.id, "staff")
    grant_principal(db_session, dimension, AccessPrincipal("user", str(admin_user.id)), "staff")
    evidence = source_ref(kind="entity", asset_id=secret.id, label=secret.canonical_name)
    secret_id = str(secret.id)
    if legacy:
        evidence = {"kind": "legacy_source", "locator": {"quote": secret.canonical_name}}
    operation = create_operation_type(
        db_session,
        project=operational_project,
        name="source_review",
        display_name="Source review",
        target_entity_type="review_task",
        approval_policy={"requires_approval": True},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    db_session.commit()
    created = publisher.post(
        "/api/ontology/operation-runs",
        params={"project_id": str(operational_project.id)},
        json={
            "operation_type_id": str(operation.id),
            "target_entity_id": str(target.id),
            "source_refs": [evidence],
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["source_refs"] == [evidence]
    source = visitor.get(f"/api/public-apps/{link}/ontology/entities/{secret_id}", headers=headers)
    assert source.status_code == 404, source.text
    path = f"/api/public-apps/{link}/ontology/operation-runs"
    response = visitor.get(path + (f"/{created.json()['id']}" if detail else ""), headers=headers)
    (tmp_path / "native-created.json").write_text(created.text)
    (tmp_path / "source-refused.json").write_text(source.text)
    (tmp_path / "public-response.json").write_text(response.text)
    assert response.status_code == 200, response.text
    read = response.json() if detail else response.json()[0]
    assert read["source_refs"] == [] and read["source_refs_withheld"]
    assert "Private acquisition source sentinel" not in response.text
    run_id = uuid.UUID(created.json()["id"])
    native = publisher.get(f"/api/ontology/operation-runs/{run_id}")
    assert native.status_code == 200, native.text
    assert native.json()["source_refs"] == [evidence]
    assert not native.json()["source_refs_withheld"]
    with owner_role(db_session):
        stored = db_session.exec(
            select(OntologyOperationRun.source_refs).where(OntologyOperationRun.id == run_id)
        ).one()
        assert stored == [evidence]


@pytest.mark.parametrize("detail", [True, False], ids=["detail", "list"])
@pytest.mark.parametrize("operation", ["read", "embed"])
def test_public_run_withholds_failure_progress_quoting_protected_target(
    publisher,
    visitor,
    db_session,
    operational_project,
    admin_user,
    app_actor,
    detail,
    operation,
    tmp_path,
):
    _, link, user, headers = app_actor
    target = _task(db_session, operational_project, salary="Private progress value sentinel")
    target_id = str(target.id)
    run = _run(db_session, operational_project, admin_user, target, "failed_agent_review")
    run_id = str(run.id)
    fail_agent_run(
        db_session,
        run,
        f"Invalid recipient: {target.properties['salary']}",
        actor_id=admin_user.id,
    )
    dimension = define_dimension(db_session, operational_project, "progress_access", ["staff"])
    if operation == "read":
        _protect_property(db_session, dimension, target, "salary", "staff")
    else:
        restrict_operation(
            db_session, dimension, "entity", target.id, "embed", "staff", property_name="salary"
        )
    grant_principal(db_session, dimension, AccessPrincipal("user", str(admin_user.id)), "staff")
    db_session.commit()
    target_read = visitor.get(
        f"/api/public-apps/{link}/ontology/entities/{target_id}", headers=headers
    )
    assert target_read.status_code == 200, target_read.text
    assert "Private progress value sentinel" not in target_read.text
    path = f"/api/public-apps/{link}/ontology/operation-runs"
    response = visitor.get(path + (f"/{run_id}" if detail else ""), headers=headers)
    (tmp_path / "public-response.json").write_text(response.text)
    (tmp_path / "target-response.json").write_text(target_read.text)
    assert response.status_code == 200, response.text
    record = response.json() if detail else response.json()[0]
    assert record["parameters_withheld"] and record["policy_decision_withheld"]
    assert "Private progress value sentinel" not in record["error"]
    assert record["progress_status"] == "failed" and record["progress_stage"] == "failed"
    assert record["progress_stages_completed"] == 1
    assert record["progress_detail"] is None and record["progress_detail_withheld"]
    assert "Private progress value sentinel" not in response.text
    native_path = f"/api/ontology/operation-runs/{run_id}"
    native = publisher.get(native_path)
    assert native.status_code == 200, native.text
    assert "Private progress value sentinel" in native.json()["progress_detail"]
    assert not native.json()["progress_detail_withheld"]
    viewer = publisher.get(
        native_path,
        headers={**_lodge(user), "X-Tenant-Id": str(operational_project.tenant_id)},
    )
    assert viewer.status_code == 200, viewer.text
    if operation == "read":
        assert viewer.json()["parameters_withheld"]
        assert viewer.json()["progress_detail"] is None
        assert viewer.json()["progress_detail_withheld"]
    else:
        assert "Private progress value sentinel" in viewer.json()["progress_detail"]
    with owner_role(db_session):
        stored = db_session.exec(
            select(OperationProgress.detail).where(
                OperationProgress.operation_id == uuid.UUID(run_id)
            )
        ).one()
        assert "Private progress value sentinel" in stored
