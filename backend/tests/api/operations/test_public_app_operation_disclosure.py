"""Public operation queries and mutations admit the run and its target."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    approve_operation_run,
    create_operation_run,
    create_operation_type,
)
from backend.tests.api.operations.test_public_app_operational_runtime import _run, _task
from backend.tests.api.operations.test_public_app_operational_runtime import (
    operational_project as operational_project,
)
from backend.tests.api.operations.test_public_app_operations import app_actor as app_actor
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_operation,
    restrict_record,
)

pytestmark = pytest.mark.integration


def _path(link, suffix=""):
    return f"/api/public-apps/{link}/ontology/operation-runs{suffix}"


def _deny(session, dimension, run, target, protection):
    if protection == "target_embed":
        restrict_operation(session, dimension, "entity", target.id, "embed", "staff")
    elif protection == "run_read":
        restrict_record(session, dimension, "ontology_operation_runs", run.id, "staff")
    else:
        restrict_operation(
            session,
            dimension,
            "ontology_operation",
            run.id,
            protection.removeprefix("run_"),
            "staff",
        )


@pytest.mark.parametrize("protection", ["target_embed", "run_read", "run_embed"])
def test_public_run_list_admits_sparse_cohort_before_limit_and_matches_counts(
    visitor, db_session, operational_project, admin_user, app_actor, protection
):
    _, link, user, headers = app_actor
    project = operational_project
    dimension = define_dimension(db_session, project, "run_disclosure", ["staff"])
    opened_target = _task(db_session, project, "Open task")
    opened = _run(db_session, project, admin_user, opened_target, "open_review")
    for index in range(3):
        target = _task(db_session, project, f"Restricted task {index}")
        run = _run(db_session, project, admin_user, target, f"restricted_review_{index}")
        # Denied rows lead the native descending order. Filtering after LIMIT
        # would return an empty page instead of the eligible older run.
        run.created_at = datetime.now(timezone.utc) + timedelta(seconds=index + 1)
        db_session.add(run)
        _deny(db_session, dimension, run, target, protection)
    db_session.commit()

    runtime = visitor.get(f"/api/public-apps/{link}/ontology/operational-runtime", headers=headers)
    assert runtime.status_code == 200, runtime.text
    assert runtime.json()["object_types"][0]["open_operation_count"] == 1
    listed = visitor.get(_path(link), params={"limit": 1}, headers=headers)
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [str(opened.id)], listed.text
    full = visitor.get(_path(link), headers=headers)
    assert full.status_code == 200, full.text
    assert len(full.json()) == 1

    grant_principal(db_session, dimension, AccessPrincipal("user", str(user.id)), "staff")
    db_session.commit()
    restored = visitor.get(_path(link), headers=headers)
    assert restored.status_code == 200, restored.text
    assert len(restored.json()) == 4


@pytest.mark.parametrize("protection", ["target_embed", "run_read", "run_embed"])
def test_entity_operations_admits_target_and_runs(
    visitor, db_session, operational_project, admin_user, app_actor, protection
):
    _, link, _, headers = app_actor
    project = operational_project
    target = _task(db_session, project)
    opened = _run(db_session, project, admin_user, target, "open_review")
    restricted = _run(db_session, project, admin_user, target, "restricted_review")
    dimension = define_dimension(db_session, project, "run_disclosure", ["staff"])
    _deny(db_session, dimension, restricted, target, protection)
    db_session.commit()
    response = visitor.get(
        f"/api/public-apps/{link}/ontology/entities/{target.id}/operations", headers=headers
    )
    if protection == "target_embed":
        assert response.status_code == 404, response.text
    else:
        assert response.status_code == 200, response.text
        assert [row["id"] for row in response.json()["runs"]] == [str(opened.id)]


def test_entity_operation_availability_does_not_disclose_withheld_state(
    visitor, db_session, operational_project, admin_user, app_actor
):
    _, link, user, headers = app_actor
    project = operational_project
    target = _task(db_session, project, salary="Restricted state input")
    operation = create_operation_type(
        db_session,
        project=project,
        name="queued_only",
        display_name="Queued only",
        target_entity_type="review_task",
        allowed_source_states=["queued"],
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    operation_id, target_id = str(operation.id), str(target.id)
    db_session.commit()
    path = f"/api/public-apps/{link}/ontology/entities/{target_id}/operations"
    opened = visitor.get(path, headers=headers)
    assert opened.status_code == 200, opened.text
    assert operation_id in {row["id"] for row in opened.json()["operation_types"]}
    dimension = define_dimension(db_session, project, "state_disclosure", ["staff"])
    restrict_operation(
        db_session, dimension, "entity", target.id, "embed", "staff", property_name="salary"
    )
    db_session.commit()
    runtime = visitor.get(f"/api/public-apps/{link}/ontology/operational-runtime", headers=headers)
    assert runtime.status_code == 200, runtime.text
    assert runtime.json()["objects"][0]["state_visibility"] == "withheld"
    hidden = visitor.get(path, headers=headers)
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["operation_types"] == [], hidden.text
    grant_principal(db_session, dimension, AccessPrincipal("user", str(user.id)), "staff")
    db_session.commit()
    restored = visitor.get(path, headers=headers)
    assert restored.status_code == 200, restored.text
    assert operation_id in {row["id"] for row in restored.json()["operation_types"]}


def test_public_run_decision_does_not_disclose_withheld_state(
    visitor, db_session, operational_project, admin_user, app_actor
):
    _, link, _, headers = app_actor
    project = operational_project
    target = _task(db_session, project, salary="Restricted state input")
    run = _run(db_session, project, admin_user, target, "state_review")
    run_id = str(run.id)
    dimension = define_dimension(db_session, project, "state_disclosure", ["staff"])
    restrict_operation(
        db_session, dimension, "entity", target.id, "embed", "staff", property_name="salary"
    )
    db_session.commit()
    runtime = visitor.get(f"/api/public-apps/{link}/ontology/operational-runtime", headers=headers)
    assert runtime.status_code == 200, runtime.text
    assert runtime.json()["objects"][0]["state_visibility"] == "withheld"
    response = visitor.get(_path(link, f"/{run_id}"), headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["parameters_withheld"] is True
    assert response.json()["policy_decision_withheld"] is True
    assert response.json()["policy_decision"].get("object_state") is None, response.text


@pytest.mark.parametrize("foreign_tenant", [False, True])
def test_public_operations_refuse_malformed_foreign_target_pointer(
    visitor,
    db_session,
    operational_project,
    admin_user,
    app_actor,
    provisioned_tenant,
    foreign_tenant,
):
    _, link, _, headers = app_actor
    project = operational_project
    target = _task(db_session, project)
    run = _run(db_session, project, admin_user, target, "linked_review")
    run_id = str(run.id)
    with owner_role(db_session):
        other = Project(
            tenant_id=provisioned_tenant.id if foreign_tenant else project.tenant_id,
            owner_id=admin_user.id,
            name="Another project",
        )
        db_session.add(other)
        db_session.commit()
    with tenant_scope(other.tenant_id), owner_role(db_session):
        foreign = _task(db_session, other, "Foreign target")
        foreign_id = foreign.id
    # The schema's simple target FK permits this malformed older pointer; no
    # normal operation constructor is used to create incoherent records.
    with owner_role(db_session):
        db_session.execute(
            text("UPDATE ontology_operation_runs SET target_entity_id=:target WHERE id=:run"),
            {"target": foreign_id, "run": run_id},
        )
        db_session.commit()
    listed = visitor.get(_path(link), headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json() == []
    for suffix in ("", "/events"):
        response = visitor.get(_path(link, f"/{run_id}{suffix}"), headers=headers)
        assert response.status_code == 404, response.text
    response = visitor.post(_path(link, f"/{run_id}/approve"), headers=headers)
    assert response.status_code == 404, response.text


def test_public_main_run_cannot_disclose_or_mutate_draft_only_target(
    visitor, db_session, operational_project, admin_user, app_actor
):
    _, link, _, headers = app_actor
    project = operational_project
    target = _task(db_session, project)
    run = _run(db_session, project, admin_user, target, "draft_pointer_review")
    run_id = str(run.id)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Private draft",
        created_by=admin_user.id,
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id), owner_role(db_session):
        draft = _task(db_session, project, "Draft-only target")
        assert draft.project_branch_id == branch.id
        draft_id = draft.id
    with owner_role(db_session):
        db_session.execute(
            text("UPDATE ontology_operation_runs SET target_entity_id=:target WHERE id=:run"),
            {"target": draft_id, "run": run_id},
        )
        db_session.commit()
    listed = visitor.get(_path(link), headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json() == []
    for suffix in ("", "/events"):
        response = visitor.get(_path(link, f"/{run_id}{suffix}"), headers=headers)
        assert response.status_code == 404, response.text
    response = visitor.post(_path(link, f"/{run_id}/approve"), headers=headers)
    assert response.status_code == 404, response.text


_BY_ID = [
    ("GET", "", None),
    ("GET", "/events", None),
    ("POST", "/approve", None),
    ("POST", "/execute", None),
    ("POST", "/cancel", None),
    ("POST", "/request-revision", None),
    ("PATCH", "/parameters", {"parameters": {}}),
    ("PATCH", "/target-properties", {"properties": {}}),
]


@pytest.mark.parametrize(
    "protection,method,suffix,body",
    [(protection, *case) for protection in ("run_read", "run_embed") for case in _BY_ID]
    + [("run_write", *case) for case in _BY_ID if case[0] != "GET"],
)
def test_public_by_id_admits_run_asset_before_read_or_mutation(
    visitor,
    db_session,
    operational_project,
    admin_user,
    app_actor,
    protection,
    method,
    suffix,
    body,
):
    _, link, user, headers = app_actor
    project = operational_project
    target = _task(db_session, project)
    run = _run(db_session, project, admin_user, target, "restricted_review")
    if suffix == "/execute":
        # Make execution genuinely eligible before applying the denied floor;
        # a pending-approval policy refusal must not masquerade as this guard.
        approve_operation_run(
            db_session,
            run=run,
            actor_id=user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
        db_session.commit()
    run_id = str(run.id)
    dimension = define_dimension(db_session, project, "run_disclosure", ["staff"])
    _deny(db_session, dimension, run, target, protection)
    db_session.commit()
    response = visitor.request(
        method, _path(link, f"/{run_id}{suffix}"), json=body, headers=headers
    )
    assert response.status_code == 404, response.text
    grant_principal(db_session, dimension, AccessPrincipal("user", str(user.id)), "staff")
    db_session.commit()
    restored = visitor.get(_path(link, f"/{run_id}"), headers=headers)
    assert restored.status_code == 200, restored.text
