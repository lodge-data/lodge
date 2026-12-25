"""Recovered jobs start with their persisted viewer before reading protected content."""

import uuid

import pytest
from dramatiq import Message
from dramatiq.broker import MessageProxy
from dramatiq.middleware import SkipMessage
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal, principal_scope
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import Conversation
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import TenantContextMiddleware, access_context, runtime


@pytest.mark.parametrize("active", [True, False])
def test_goal_recovery_restores_owner_before_opening_its_conversation(
    engine, owner_engine, access_fixture: AccessFixture, monkeypatch, active
):
    f = access_fixture
    with Session(owner_engine) as session:
        conversation = Conversation(
            project_id=f.project, tenant_id=f.tenant, user_id=uuid.UUID(f.principal.principal_id)
        )
        session.add(conversation)
        session.flush()
        goal = ConversationAgentGoal(
            project_id=f.project,
            tenant_id=f.tenant,
            conversation_id=conversation.id,
            user_id=conversation.user_id,
            objective="Recover an authorized goal",
        )
        session.add(goal)
        session.flush()
        goal_id, conversation_id = goal.id, conversation.id
        tuple_id = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        session.execute(
            text("UPDATE conversations SET own_access_tuple_id = :tuple WHERE id = :id"),
            {"tuple": tuple_id, "id": conversation_id},
        )
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[f.first],
        )
        session.commit()
        session.execute(
            text("UPDATE users SET is_active = :active WHERE id = :id"),
            {"active": active, "id": f.principal.principal_id},
        )
        session.commit()
    monkeypatch.setattr(runtime, "get_session", lambda: Session(engine))
    monkeypatch.setattr(access_context, "_worker_pid", None)
    access_context.mark_worker_process()
    middleware = access_context.WorkerAccessMiddleware()
    message = MessageProxy(
        Message(
            queue_name="default",
            actor_name="continue_agent_goal",
            args=(str(goal_id),),
            kwargs={},
            options={},
        )
    )
    with tenant_scope(None), principal_scope(None):
        TenantContextMiddleware().before_process_message(None, message)
        if not active:
            with pytest.raises(SkipMessage, match="no active persisted principal"):
                middleware.before_process_message(None, message)
            assert message.failed
            assert get_access_principal() is None
            middleware.after_skip_message(None, message)
            return
        middleware.before_process_message(None, message)
        try:
            assert get_access_principal() == f.principal
            assert get_tenant_id() == f.tenant
            assert not access_context.system_access_active()
            with Session(engine) as session:
                assert session.get(Conversation, conversation_id) is not None
        finally:
            middleware.after_process_message(None, message)
    wrong_tenant = MessageProxy(message.copy(options={"tenant_id": str(uuid.uuid4())}))
    with tenant_scope(None), principal_scope(None):
        TenantContextMiddleware().before_process_message(None, wrong_tenant)
        try:
            with pytest.raises(SkipMessage, match="cannot restore"):
                middleware.before_process_message(None, wrong_tenant)
            assert wrong_tenant.failed
            assert not access_context.system_access_active()
        finally:
            middleware.after_skip_message(None, wrong_tenant)
