"""Published apps read operational records through the viewer's governed scope."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.tests.api.access.test_public_app_guests import _guest_link_app, _invite, _sign_in
from backend.tests.api.access.test_public_app_guests import mailbox as mailbox
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _other_project, _publish
from backend.tests.integration.access.test_operation_runs_access import _protect_property
from backend.tests.support.guest_access import (
    define_dimension,
    grant_guest,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def operational_project(db_session, project):
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="review_task",
            display_name="Review task",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "queued",
                "states": [{"name": "queued", "display_name": "Queued"}],
            },
        )
    )
    db_session.commit()
    return project


def _task(session, project, name="Review the proposal", **properties):
    task = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="review_task",
        canonical_name=name,
        properties={"priority": "high", **properties},
    )
    session.add(task)
    session.commit()
    return task


def _run(session, project, actor, task, name):
    operation = create_operation_type(
        session,
        project=project,
        name=name,
        display_name=name,
        target_entity_type="review_task",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=actor.id,
    )
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=task,
        actor_id=actor.id,
        proposed_by_kind="user",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    session.commit()
    return run


def _runtime(visitor, token, headers=None, **params):
    response = visitor.get(
        f"/api/public-apps/{token}/ontology/operational-runtime",
        params=params,
        headers=headers or {},
    )
    assert response.status_code == 200, response.text
    return response


def test_public_manifest_serves_governed_operational_runtime(
    publisher, visitor, db_session, operational_project
) -> None:
    project = operational_project
    task = _task(db_session, project)
    task_id = str(task.id)
    token = _publish(publisher, _app_workspace(publisher, project))["token"]

    manifest = visitor.get(f"/api/public-apps/{token}")
    assert manifest.status_code == 200, manifest.text
    assert {
        "method": "GET",
        "source_path": "/ontology/operational-runtime",
        "path": "/ontology/operational-runtime",
    } in manifest.json()["routes"]

    response = _runtime(visitor, token)
    body = response.json()
    assert body["total"] == 1
    assert body["has_more"] is False
    assert len(body["objects"]) == 1
    row = body["objects"][0]
    assert row["id"] == task_id
    assert row["canonical_name"] == "Review the proposal"
    assert row["properties"]["priority"] == "high"
    assert row["state"] == "queued"
    assert row["state_visibility"] == "accessible"


@pytest.mark.parametrize("operation", ["read", "embed"])
def test_public_runtime_filters_rows_and_counts_before_pagination(
    publisher, visitor, db_session, operational_project, operation
):
    project = operational_project
    opened = _task(db_session, project, "Open task")
    hidden = _task(db_session, project, "Hidden task")
    open_id, hidden_id = str(opened.id), str(hidden.id)
    dimension = define_dimension(db_session, project, "runtime-access", ["staff"])
    if operation == "read":
        restrict_entity(db_session, dimension, hidden.id, "staff")
    else:
        restrict_operation(db_session, dimension, "entity", hidden.id, "embed", "staff")
    db_session.commit()
    token = _publish(publisher, _app_workspace(publisher, project))["token"]

    response = _runtime(visitor, token, limit=1)
    body = response.json()
    assert [row["id"] for row in body["objects"]] == [open_id]
    assert body["total"] == 1
    assert body["has_more"] is False
    assert hidden_id not in response.text and "Hidden task" not in response.text


def test_public_runtime_confines_project_and_preserves_paging(
    publisher, visitor, db_session, operational_project, admin_user
):
    project = operational_project
    names = {"First visible task", "Second visible task"}
    ids = {str(_task(db_session, project, name).id) for name in names}
    other = _other_project(db_session, admin_user)
    foreign = _task(db_session, other, "Foreign task")
    foreign_id = str(foreign.id)
    token = _publish(publisher, _app_workspace(publisher, project))["token"]

    refused = visitor.get(
        f"/api/public-apps/{token}/ontology/operational-runtime",
        params={"project_id": str(other.id)},
    )
    assert (refused.status_code, refused.json()) == (404, {"detail": "Not found"})
    first = _runtime(visitor, token, project_id=str(project.id), limit=1).json()
    assert len(first["objects"]) == 1 and first["total"] == 2
    assert first["has_more"] is True and first["next_offset"] == 1
    second = _runtime(visitor, token, limit=1, offset=1).json()
    assert second["has_more"] is False and second["next_offset"] is None
    assert {first["objects"][0]["id"], second["objects"][0]["id"]} == ids
    assert foreign_id not in str(first) + str(second)
    filtered = _runtime(visitor, token, query="Second visible").json()
    assert [row["canonical_name"] for row in filtered["objects"]] == ["Second visible task"]


@pytest.mark.parametrize("operation", ["read", "embed"])
def test_public_runtime_withholds_derived_state_context_and_errors(
    publisher, visitor, db_session, operational_project, admin_user, operation
):
    project = operational_project
    secret = "private-recipient@example.invalid"
    task = _task(db_session, project, secret=secret)
    task_id = task.id
    run = _run(db_session, project, admin_user, task, "review_secret")
    run.error = f"recipient {secret!r} is invalid"
    db_session.add(run)
    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == task_id)
    ).one()
    state.state_context = {"recipient": secret}
    db_session.add(state)
    db_session.flush()
    dimension = define_dimension(db_session, project, "runtime-field-access", ["staff"])
    if operation == "read":
        _protect_property(db_session, dimension, task, "secret", "staff")
    else:
        restrict_operation(
            db_session, dimension, "entity", task_id, "embed", "staff", property_name="secret"
        )
    db_session.commit()
    token = _publish(publisher, _app_workspace(publisher, project))["token"]

    response = _runtime(visitor, token)
    row = response.json()["objects"][0]
    assert row["id"] == str(task_id)
    assert "secret" not in row["properties"]
    assert row["state"] is None and row["state_visibility"] == "withheld"
    assert row["state_context"] == {}
    assert row["latest_operation"]["error"] is not None
    assert "withheld" in row["latest_operation"]["error"]
    assert secret not in response.text


def test_public_runtime_run_counts_and_latest_use_the_same_public_cohort(
    publisher, visitor, db_session, operational_project, admin_user
):
    project = operational_project
    task = _task(db_session, project)
    visible = _run(db_session, project, admin_user, task, "visible_review")
    visible_id = str(visible.id)
    hidden = _run(db_session, project, admin_user, task, "hidden_review")
    hidden_id = str(hidden.id)
    hidden.error = "internal-only run details"
    hidden.updated_at = datetime.now(timezone.utc) + timedelta(minutes=1)
    db_session.add(hidden)
    dimension = define_dimension(db_session, project, "runtime-run-access", ["staff"])
    restrict_operation(db_session, dimension, "ontology_operation", hidden.id, "embed", "staff")
    db_session.commit()
    token = _publish(publisher, _app_workspace(publisher, project))["token"]

    response = _runtime(visitor, token)
    body = response.json()
    row = body["objects"][0]
    assert row["latest_operation"]["id"] == visible_id
    assert row["open_operation_count"] == row["pending_approval_count"] == 1
    assert body["object_types"][0]["open_operation_count"] == 1
    assert body["object_types"][0]["pending_approval_count"] == 1
    assert hidden_id not in response.text and "internal-only" not in response.text


def test_revocation_and_read_only_boundary_apply_to_runtime(
    publisher, visitor, db_session, operational_project
):
    project = operational_project
    _task(db_session, project)
    workspace = _app_workspace(publisher, project)
    token = _publish(publisher, workspace)["token"]
    _runtime(visitor, token)
    path = f"/api/public-apps/{token}/ontology/operational-runtime"
    assert visitor.post(path, json={}).status_code in {404, 405}
    assert publisher.delete(f"/api/app-workspaces/{workspace['id']}/publication").status_code == 204
    revoked = visitor.get(path)
    assert revoked.status_code == 404 and revoked.json() == {"detail": "Not found"}


def test_public_runtime_isolated_viewers_receive_only_their_own_records(
    publisher, visitor, db_session, operational_project, mailbox
):
    project = operational_project
    publisher.headers["X-Tenant-Id"] = str(project.tenant_id)
    _task(db_session, project, "Shared task")
    first_id = _task(db_session, project, "First viewer task").id
    second_id = _task(db_session, project, "Second viewer task").id
    dimension = define_dimension(db_session, project, "runtime-viewer", ["first", "second"])
    restrict_entity(db_session, dimension, first_id, "first")
    restrict_entity(db_session, dimension, second_id, "second")
    workspace, token = _guest_link_app(publisher, project, db_session)
    first = _invite(publisher, workspace, "first@example.com")
    second = _invite(publisher, workspace, "second@example.com")
    grant_guest(db_session, dimension, first["id"], "first")
    grant_guest(db_session, dimension, second["id"], "second")
    first_headers = _sign_in(visitor, mailbox, token, "first@example.com")
    second_headers = _sign_in(visitor, mailbox, token, "second@example.com")

    for headers, allowed in (
        (first_headers, "First viewer task"),
        (second_headers, "Second viewer task"),
        (first_headers, "First viewer task"),
    ):
        response = _runtime(visitor, token, headers=headers)
        body = response.json()
        assert {row["canonical_name"] for row in body["objects"]} == {"Shared task", allowed}
        assert body["total"] == 2
        cache_control = response.headers["cache-control"]
        assert cache_control.startswith("private,")
        assert "no-cache" in cache_control or "no-store" in cache_control
