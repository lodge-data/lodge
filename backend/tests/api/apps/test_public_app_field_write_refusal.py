"""A published app's edit of a field the viewer may not change is refused by name.

The viewer can open the record, so the refusal says which of the fields they
sent were refused (``field_not_editable``) instead of the uniform "Not found."
a hidden record gets. A field they may change still saves, and the real value
of the refused field is untouched.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.operations.test_public_app_operational_runtime import _task
from backend.tests.api.operations.test_public_app_operational_runtime import (
    operational_project as operational_project,
)
from backend.tests.api.operations.test_public_app_operations import app_actor as app_actor
from backend.tests.support.guest_access import (
    define_dimension,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration

_EFFECTS = {
    "version": 1,
    "effects": [
        {
            "kind": "update_target_properties",
            "properties": {
                "reviewed_priority": {"target_property": "priority"},
                "reviewed_salary": {"target_property": "salary"},
            },
        }
    ],
}


def _review_run(session, project, actor, task):
    operation = create_operation_type(
        session,
        project=project,
        name=f"salary_review_{uuid.uuid4().hex[:8]}",
        display_name="Salary review",
        target_entity_type="review_task",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        effect_schema=_EFFECTS,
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


def _protect_read(session, project, task) -> None:
    """Only ``finance`` key holders read the salary; the app viewer holds none."""
    dimension = define_dimension(session, project, "salary_access", ["finance"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(dimension.dimension, frozenset({dimension.keys["finance"]}))})
    )
    with owner_role(session):
        set_rule_properties(
            session, project.id, AssetKind.ENTITY, task.id, uuid.uuid4(), {"salary": requirement}
        )
    session.commit()


def _patch(visitor, link, headers, run, properties):
    return visitor.patch(
        f"/api/public-apps/{link}/ontology/operation-runs/{run.id}/target-properties",
        json={"properties": properties},
        headers=headers,
    )


def _stored_salary(session, task) -> str | None:
    with owner_role(session):
        return session.execute(
            text(
                "SELECT coalesce((SELECT value #>> '{}' FROM entity_restricted_properties "
                "WHERE entity_id=:id AND property_name='salary'), "
                "(SELECT properties::jsonb ->> 'salary' FROM entities WHERE id=:id))"
            ),
            {"id": task.id},
        ).scalar()


@pytest.mark.parametrize("restriction", ["read", "write"])
def test_app_edit_of_a_withheld_field_is_refused_by_name(
    visitor, db_session, operational_project, admin_user, app_actor, restriction
):
    _, link, _, headers = app_actor
    task = _task(db_session, operational_project, salary="95000")
    run = _review_run(db_session, operational_project, admin_user, task)
    if restriction == "read":
        _protect_read(db_session, operational_project, task)
    else:
        dimension = define_dimension(db_session, operational_project, "salary_edit", ["finance"])
        restrict_operation(
            db_session, dimension, "entity", task.id, "write", "finance", property_name="salary"
        )
        db_session.commit()

    refused = _patch(visitor, link, headers, run, {"salary": "1"})

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == {
        "code": "field_not_editable",
        "message": "You cannot edit these fields: salary",
        "properties": ["salary"],
    }
    assert "no-store" in refused.headers["cache-control"]
    assert _stored_salary(db_session, task) == "95000"
    saved = _patch(visitor, link, headers, run, {"priority": "low"})
    assert saved.status_code == 200, saved.text


def test_a_record_the_viewer_cannot_open_still_reads_as_not_found(
    visitor, db_session, operational_project, admin_user, app_actor
):
    _, link, _, headers = app_actor
    task = _task(db_session, operational_project, salary="95000")
    run = _review_run(db_session, operational_project, admin_user, task)
    dimension = define_dimension(db_session, operational_project, "task_scope", ["staff"])
    restrict_entity(db_session, dimension, task.id, "staff")
    db_session.commit()

    response = _patch(visitor, link, headers, run, {"salary": "1"})

    assert response.status_code == 404, response.text
    assert "salary" not in response.text
