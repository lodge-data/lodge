from __future__ import annotations

import asyncio

import pytest
from sqlmodel import Session, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_workspace import OntologyWorkspaceControlTool
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


def _run(coro):
    return asyncio.run(coro)


def _ontology_workspace(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> OntologyWorkspace:
    workspace = OntologyWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Operations",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    return workspace


def _conversation(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Operations test",
    )
    db_session.add(conversation)
    db_session.commit()
    db_session.refresh(conversation)
    return conversation


def _rule_fixture(db_session, session_factory, project, admin_user):
    """A workspace, a conversation, an operational type, and an operation."""
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="church",
            display_name="Church",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "drafting",
                "states": [{"name": "drafting", "display_name": "Drafting"}],
            },
        )
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name="Grace Church",
        properties={"owner": "ops"},
    )
    db_session.add(entity)
    from backend.modules.ontology.operations import create_operation_type

    operation_type = create_operation_type(
        db_session,
        project=project,
        name="advance",
        display_name="Advance",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    db_session.commit()
    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-rule",
            turn_index=0,
            user_id=admin_user.id,
        )
    )
    return tool, entity, operation_type


def test_a_new_rule_starts_disabled(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    """A rule that fires the moment it is written gives nobody a chance to
    simulate it first."""
    tool, _entity, operation_type = _rule_fixture(db_session, session_factory, project, admin_user)
    created = _run(
        tool.execute(
            {
                "action": "create_rule",
                "name": "advance on entry",
                "trigger_kind": "state_entered",
                "trigger_config": {"state": "drafting"},
                "operation_type_id": str(operation_type.id),
                "parameter_bindings": {"assignee": {"property": "owner"}},
            }
        )
    )
    assert created.get("ok") is True, created
    assert created["rule"]["enabled"] is False

    db_session.expire_all()
    rule = db_session.exec(select(OperationalRule)).one()
    assert rule.enabled is False
    assert rule.trigger_config == {"state": "drafting"}


def test_a_bad_cron_is_refused_at_authoring_time(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    """A bad schedule found inside a sweep is a rule that silently never runs."""
    tool, _entity, operation_type = _rule_fixture(db_session, session_factory, project, admin_user)
    result = _run(
        tool.execute(
            {
                "action": "create_rule",
                "name": "broken schedule",
                "trigger_kind": "schedule",
                "trigger_config": {"schedule": "not a cron"},
                "operation_type_id": str(operation_type.id),
            }
        )
    )
    assert result.get("ok") is not True
    assert "cron" in result["error"]
    db_session.expire_all()
    assert db_session.exec(select(OperationalRule)).all() == []


def test_a_rule_must_agree_with_its_operation_type(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    tool, _entity, operation_type = _rule_fixture(db_session, session_factory, project, admin_user)
    result = _run(
        tool.execute(
            {
                "action": "create_rule",
                "name": "mismatched",
                "entity_type": "person",
                "trigger_kind": "state_entered",
                "trigger_config": {"state": "drafting"},
                "operation_type_id": str(operation_type.id),
            }
        )
    )
    assert result.get("ok") is not True
    assert "acts on" in result["error"]


def test_simulate_writes_absolutely_nothing(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    """No run, no firing, no event. Not rolled back -- never created.

    Simulate runs the evaluator's planning path, which binds parameters and
    returns before the effect stage.
    """
    from backend.models.events.domain_events import DomainEvent
    from backend.models.knowledge.ontology_operations import OntologyOperationRun
    from backend.models.knowledge.operational_rules import OperationalRuleFiring

    tool, entity, operation_type = _rule_fixture(db_session, session_factory, project, admin_user)
    created = _run(
        tool.execute(
            {
                "action": "create_rule",
                "name": "advance on entry",
                "trigger_kind": "state_entered",
                "trigger_config": {"state": "drafting"},
                "operation_type_id": str(operation_type.id),
                "parameter_bindings": {"assignee": {"property": "owner"}},
            }
        )
    )
    assert created.get("ok") is True, created

    db_session.expire_all()
    before = (
        len(db_session.exec(select(OntologyOperationRun)).all()),
        len(db_session.exec(select(OperationalRuleFiring)).all()),
        len(db_session.exec(select(DomainEvent)).all()),
    )

    simulated = _run(
        tool.execute(
            {
                "action": "simulate_rule",
                "rule_id": created["rule"]["id"],
                "entity_id": str(entity.id),
            }
        )
    )
    assert simulated.get("ok") is True, simulated
    assert simulated["would_propose"] is True
    assert simulated["parameters"] == {"assignee": "ops"}

    db_session.expire_all()
    after = (
        len(db_session.exec(select(OntologyOperationRun)).all()),
        len(db_session.exec(select(OperationalRuleFiring)).all()),
        len(db_session.exec(select(DomainEvent)).all()),
    )
    assert after == before


def test_reads_are_reads_and_authoring_is_not(
    session_factory, project: Project, admin_user: User
) -> None:
    """Classifying a listing as a mutation would reject it for having no
    lineage, and prompt an operator for a read-only call."""
    tool = OntologyWorkspaceControlTool(
        session_factory, project.id, user_id=admin_user.id, auth_user=auth_user(admin_user)
    )
    assert tool.mutation_kind({"action": "list_rules"}) == "read"
    assert tool.mutation_kind({"action": "simulate_rule"}) == "read"
    assert tool.mutation_kind({"action": "create_rule"}) == "ontology_definition"
    assert tool.mutation_kind({"action": "set_rule_enabled"}) == "ontology_definition"


def test_enabling_a_schedule_anchors_its_cursor_at_that_moment(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    """Otherwise switching a schedule on immediately fires for a bucket that
    passed while it was off."""
    from datetime import datetime, timezone

    tool, _entity, operation_type = _rule_fixture(db_session, session_factory, project, admin_user)
    created = _run(
        tool.execute(
            {
                "action": "create_rule",
                "name": "daily",
                "trigger_kind": "schedule",
                "trigger_config": {"schedule": "0 8 * * *"},
                "operation_type_id": str(operation_type.id),
            }
        )
    )
    assert created.get("ok") is True, created
    assert created["rule"]["next_fire_at"] is None

    enabled = _run(
        tool.execute(
            {
                "action": "set_rule_enabled",
                "rule_id": created["rule"]["id"],
                "enabled": True,
            }
        )
    )
    assert enabled.get("ok") is True, enabled
    assert enabled["rule"]["enabled"] is True
    assert datetime.fromisoformat(enabled["rule"]["next_fire_at"]) > datetime.now(timezone.utc)


def test_agent_rearming_a_schedule_skips_disabled_time(
    db_session, session_factory, project, admin_user
) -> None:
    import uuid
    from datetime import datetime, timedelta, timezone

    tool, _entity, operation_type = _rule_fixture(db_session, session_factory, project, admin_user)
    created = _run(
        tool.execute(
            {
                "action": "create_rule",
                "name": "resume schedule",
                "trigger_kind": "schedule",
                "trigger_config": {"schedule": "*/30 * * * *"},
                "operation_type_id": str(operation_type.id),
            }
        )
    )
    assert created.get("ok") is True, created
    rule = db_session.get(OperationalRule, uuid.UUID(created["rule"]["id"]))
    rule.next_fire_at = datetime.now(timezone.utc) - timedelta(days=1)
    db_session.add(rule)
    db_session.commit()
    enabled = _run(
        tool.execute(
            {
                "action": "set_rule_enabled",
                "rule_id": str(rule.id),
                "enabled": True,
            }
        )
    )
    assert enabled.get("ok") is True, enabled
    assert datetime.fromisoformat(enabled["rule"]["next_fire_at"]) > datetime.now(timezone.utc)
