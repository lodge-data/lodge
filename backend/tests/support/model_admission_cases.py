"""Persisted native message and exact model contract for admission regressions."""

from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.agent.model_admission import save_native_model_admission
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.communications.conversations import Conversation, Message
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.tests.support.entity_encoder_access import native_person


@pytest.fixture
def model_admission_case(encoder_access):
    f = encoder_access

    def factory():
        return Session(f.world.engine)

    with Session(f.world.owner_engine) as owner:
        conversation = Conversation(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            user_id=f.requester,
            title="Native encoder admission",
        )
        workspace = OntologyWorkspace(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            created_by=f.requester,
            name="Governed model use",
        )
        owner.add_all([conversation, workspace])
        owner.flush()
        message = Message(
            tenant_id=f.world.f.tenant,
            conversation_id=conversation.id,
            role="user",
            content="Resolve these records with the approved encoder",
        )
        owner.add(message)
        owner.commit()
        ids = conversation.id, message.id, workspace.id
    with tenant_scope(f.world.f.tenant), native_person(f.requester, caller=f.caller):
        admission = save_native_model_admission(
            factory,
            project_id=f.world.f.project,
            conversation_id=ids[0],
            message_id=ids[1],
            caller=f.caller,
        )
    assert admission is not None
    try:
        yield SimpleNamespace(
            f=f,
            factory=factory,
            conversation_id=ids[0],
            message_id=ids[1],
            workspace_id=ids[2],
            admission=admission,
        )
    finally:
        with Session(f.world.owner_engine) as owner:
            for model, identifier in ((Conversation, ids[0]), (OntologyWorkspace, ids[2])):
                row = owner.get(model, identifier)
                if row is not None:
                    owner.delete(row)
            owner.commit()
