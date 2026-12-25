from __future__ import annotations

import uuid

from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.communications.notifications import Notification
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
)


def _entity_type(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="organization",
            display_name="Organization",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [
                    {"name": "new", "display_name": "New"},
                    {"name": "contacted", "display_name": "Contacted"},
                ],
            },
        )
    )
    session.commit()


def _entity(session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Acme Corp",
        properties={},
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def test_pending_approval_run_notifies_project_approvers(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="send_message",
        display_name="Send message",
        target_entity_type="organization",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )

    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        actor_id=None,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    assert run.status == "pending_approval"
    event = db_session.exec(
        select(DomainEvent).where(
            DomainEvent.verb == "ontology.operation.approval_requested",
        )
    ).one()
    assert event.payload["operation_run_id"] == str(run.id)
    assert event.payload["operation"] == "send_message"
    notifications = db_session.exec(
        select(Notification).where(Notification.event_id == event.id)
    ).all()
    assert [notification.user_id for notification in notifications] == [admin_user.id]
    assert notifications[0].delivery == "in_app"
    assert notifications[0].project_id == project.id
    assert notifications[0].asset_id == entity.id


def test_proposer_is_not_notified_about_their_own_pending_run(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="send_message",
        display_name="Send message",
        target_entity_type="organization",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )

    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        actor_id=admin_user.id,
        proposed_by_kind="user",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    assert run.status == "pending_approval"
    notifications = db_session.exec(select(Notification)).all()
    assert notifications == []


def test_automation_proposer_is_still_notified(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """A managed-pipeline (automation) proposal notifies the operator even
    though the run is attributed to them as the actor: they triggered the run
    and stepped away, so they are exactly who should review it. Contrast with
    a manual ('user') proposal, where the proposer is excluded."""
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="send_message",
        display_name="Send message",
        target_entity_type="organization",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )

    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        actor_id=admin_user.id,
        proposed_by_kind="managed_pipeline",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    assert run.status == "pending_approval"
    notifications = db_session.exec(select(Notification)).all()
    # The operator (proposer + owner) IS notified for the automation's proposal.
    assert [notification.user_id for notification in notifications] == [admin_user.id]


def test_branch_approval_notifies_inside_the_selected_branch(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="send_message",
        display_name="Send message",
        target_entity_type="organization",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Approval branch {uuid.uuid4()}",
    )
    db_session.add(branch)
    db_session.flush()

    with project_branch_scope(branch.id):
        run = create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=entity,
            actor_id=admin_user.id,
            proposed_by_kind="managed_pipeline",
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
        assert run.status == "pending_approval"
        assert run.project_branch_id == branch.id
        event = db_session.exec(
            select(DomainEvent).where(
                DomainEvent.verb == "ontology.operation.approval_requested",
            )
        ).one()
        assert event.payload["project_branch_id"] == str(branch.id)
        notifications = db_session.exec(
            select(Notification).where(Notification.event_id == event.id)
        ).all()
        assert [notification.user_id for notification in notifications] == [admin_user.id]
        # Addressed to a person, so written on Main and kept by a branch purge.
        assert notifications[0].project_branch_id is None
        assert notifications[0].verb == "ontology.operation.approval_requested"


def test_auto_approved_run_does_not_notify(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="mark_reviewed",
        display_name="Mark reviewed",
        target_entity_type="organization",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )

    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        actor_id=None,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    assert run.status == "approved"
    assert db_session.exec(select(Notification)).all() == []
