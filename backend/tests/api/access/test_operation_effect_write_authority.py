"""Canonical operation writes borrow the approver's current authority."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.operations.authority import run_effect_scope, run_write_authority
from backend.modules.ontology.operations.errors import OperationPolicyError
from backend.modules.ontology.operations.route_planning import _assert_plan_writable
from backend.modules.ontology.record_rendering import render_entity
from backend.modules.permissions.data_access.operation_gate import OperationRefused
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_entity
from backend.tests.support.tenants import add_tenant

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _target(session: Session, project: Project, name: str = "Draft") -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="message_draft",
        canonical_name=name,
        properties={"body": "Sealed amount", "subject": "Open"},
    )
    session.add(entity)
    session.flush()
    return entity


def _run(project: Project, approver: User | None):
    return SimpleNamespace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        approved_by=approver.id if approver else None,
        executed_by=None,
        proposed_by=None,
    )


def test_property_write_requires_the_approvers_current_key(
    db_session: Session, project: Project, member: User
) -> None:
    target = _target(db_session, project)
    keys = define_dimension(db_session, project, "write_authority", ["cleared"])
    _protect_property(db_session, keys, target, "body", "cleared")
    run = _run(project, member)
    with run_effect_scope(db_session, run):
        with pytest.raises(OperationRefused):
            apply_action_writeback(
                db_session,
                target,
                properties={"body": "Forged"},
                authority="principal",
                actor_id=member.id,
                operation_run_id=None,
            )
        grant_principal(db_session, keys, AccessPrincipal("user", str(member.id)), "cleared")
        apply_action_writeback(
            db_session,
            target,
            properties={"body": "Revised"},
            authority="principal",
            actor_id=member.id,
            operation_run_id=None,
        )
        assert render_entity(db_session, target)["properties"]["body"] == "Revised"


def test_unrelated_operation_property_write_preserves_protected_value(
    db_session: Session, project: Project, member: User
) -> None:
    target = _target(db_session, project)
    keys = define_dimension(db_session, project, "write_authority", ["cleared"])
    _protect_property(db_session, keys, target, "body", "cleared")
    with run_effect_scope(db_session, _run(project, member)):
        apply_action_writeback(
            db_session,
            target,
            properties={"subject": "Corrected"},
            authority="principal",
            actor_id=member.id,
            operation_run_id=None,
        )
        assert render_entity(db_session, target)["properties"]["subject"] == "Corrected"
        assert "body" not in render_entity(db_session, target)["properties"]


def test_actorless_operation_does_not_gain_system_authority(db_session: Session, project: Project):
    with pytest.raises(OperationPolicyError, match="active project member"):
        run_write_authority(db_session, _run(project, None))


def test_departed_approver_has_no_authority(db_session: Session, project: Project):
    departed = User(
        tenant_id=project.tenant_id,
        email="departed@example.test",
        display_name="Departed",
        is_active=True,
    )
    db_session.add(departed)
    db_session.flush()
    with pytest.raises(OperationPolicyError, match="active project member"):
        run_write_authority(db_session, _run(project, departed))


def test_plan_checks_every_resource_before_any_write(
    db_session: Session, project: Project, member: User
):
    target = _target(db_session, project)
    open_resource = _target(db_session, project, "Open resource")
    restricted_resource = _target(db_session, project, "Restricted resource")
    keys = define_dimension(db_session, project, "plan_authority", ["cleared"])
    _protect_property(db_session, keys, restricted_resource, "planned_route", "cleared")
    with _as(project, member) as principal:
        with pytest.raises(OperationPolicyError):
            _assert_plan_writable(target, [open_resource, restricted_resource], session=db_session)
        assert "planned_route" not in open_resource.properties
        grant_principal(db_session, keys, principal, "cleared")
        _assert_plan_writable(target, [open_resource, restricted_resource], session=db_session)


def test_hidden_resource_refuses_the_whole_plan(
    db_session: Session, project: Project, member: User
):
    target = _target(db_session, project)
    hidden = _target(db_session, project, "Hidden")
    keys = define_dimension(db_session, project, "plan_authority", ["cleared"])
    restrict_entity(db_session, keys, hidden.id, "cleared")
    with _as(project, member):
        with pytest.raises(OperationPolicyError):
            _assert_plan_writable(target, [hidden], session=db_session)


@pytest.mark.parametrize("changed", ["inactive", "other_tenant"])
def test_cached_approver_cannot_keep_revoked_or_cross_tenant_authority(
    db_session, project, admin_user, changed
):
    from sqlalchemy import text

    run = _run(project, admin_user)
    assert run_write_authority(db_session, run) == "principal"
    if changed == "inactive":
        db_session.execute(
            text("UPDATE users SET is_active=false WHERE id=:id"),
            {"id": admin_user.id},
            execution_options={"synchronize_session": False},
        )
    else:
        db_session.execute(
            text("UPDATE users SET tenant_id=:tenant WHERE id=:id"),
            {"id": admin_user.id, "tenant": add_tenant(db_session)},
            execution_options={"synchronize_session": False},
        )
    with pytest.raises(OperationPolicyError, match="active project member"):
        run_write_authority(db_session, run)
