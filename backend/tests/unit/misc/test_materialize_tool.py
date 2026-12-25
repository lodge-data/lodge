"""Contract tests for the materialize agent tool. The write path itself
(``create_entity``/``create_relationship`` through the manual projection
boundary) is exercised end-to-end elsewhere; these pin the tool wrapper:
schema, governance classification, input guards, and the provenance the
loop's mutation gate requires on every non-read write."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.materialize_tool import MaterializeOntologyRecordsTool
from backend.core.agent.provenance import provenance_emitted
from backend.models.assets.edges import AssetEdge
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project

pytestmark = pytest.mark.asyncio


def _tool() -> MaterializeOntologyRecordsTool:
    # Factory is never called for the guard/contract paths under test.
    return MaterializeOntologyRecordsTool(lambda: None, uuid.uuid4())


def _entity_type(session: Session, project: Project, name: str) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.title(),
        )
    )
    session.commit()


def _existing_entity(session: Session, project: Project, etype: str, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=etype,
        canonical_name=name,
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _conversation(session: Session, project: Project, admin_user) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="agent research run",
    )
    session.add(conversation)
    session.commit()
    session.refresh(conversation)
    return conversation


def _context(conversation: Conversation, admin_user) -> AgentInvocationContext:
    return AgentInvocationContext(
        conversation_id=conversation.id,
        model_id="test-model",
        tool_name="materialize_ontology_records",
        tool_call_id="call-1",
        turn_index=0,
        user_id=admin_user.id,
    )


def _agent_action_edges(session: Session, entity_id: uuid.UUID) -> list[AssetEdge]:
    return list(
        session.exec(
            select(AssetEdge).where(
                AssetEdge.downstream_id == entity_id,
                AssetEdge.edge_type == "agent_action",
            )
        ).all()
    )


async def test_schema_and_governance_contract() -> None:
    tool = _tool()
    assert tool.name() == "materialize_ontology_records"
    # It writes to the ontology -> not read-only, and classified for the gate.
    assert tool.is_read_only() is False
    assert tool.mutation_kind({}) == "ontology_write"
    schema = tool.schema()
    assert schema["name"] == "materialize_ontology_records"
    props = schema["parameters"]["properties"]
    assert "entities" in props and "relationships" in props
    relationship_fields = props["relationships"]["items"]["properties"]
    assert {"valid_from", "valid_to", "distinct_valid_from"} <= set(relationship_fields)
    assert schema["parameters"]["required"] == ["entities"]


async def test_empty_entities_is_rejected_without_touching_db() -> None:
    tool = _tool()
    result = await tool.execute({"entities": []})
    assert result["ok"] is False
    assert "entities" in result["error"]


async def test_missing_entities_key_is_rejected() -> None:
    tool = _tool()
    result = await tool.execute({})
    assert result["ok"] is False


async def test_oversized_batch_is_rejected_before_db() -> None:
    tool = _tool()
    entities = [{"type": "person", "name": f"p{i}"} for i in range(401)]
    result = await tool.execute({"entities": entities})
    assert result["ok"] is False
    assert "too many records" in result["error"]


async def test_reused_entity_still_emits_provenance(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    """The live bug: materializing an entity that already exists resolves to
    the existing one (zero new rows) yet is a legitimate success. It must
    record agent-action provenance and pass the loop's mutation gate -- not
    be rejected as "missing provenance" when it wrote no new rows."""
    _entity_type(db_session, project, "email_campaign")
    existing = _existing_entity(db_session, project, "email_campaign", "Fall Appeal")
    conversation = _conversation(db_session, project, admin_user)

    tool = MaterializeOntologyRecordsTool(session_factory, project.id, user_id=admin_user.id)
    tool.set_invocation_context(_context(conversation, admin_user))
    result = await tool.execute(
        {"entities": [{"type": "email_campaign", "name": "Fall Appeal"}]}
    )

    assert result["ok"] is True
    assert result["entities_created"] == 0
    assert result["entities_reused"] == 1
    assert result["entities"][0]["entity_id"] == str(existing.id)
    # The fix: a reuse-only call emits provenance so the loop gate accepts it.
    assert provenance_emitted(result) is True
    assert result["_provenance"]["records"] == 1
    edges = _agent_action_edges(db_session, existing.id)
    assert len(edges) == 1
    assert edges[0].upstream_kind == "conversation"
    assert edges[0].upstream_id == conversation.id
    assert edges[0].edge_metadata["ai_provenance"]["reused"] is True


async def test_unknown_entity_type_surfaces_real_error(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    """A call that resolves nothing (unknown type) must fail with the real
    reason, not a zero-provenance success the gate masks behind a generic
    "missing provenance" message telling the agent to cite source_refs the
    tool has no parameter for."""
    conversation = _conversation(db_session, project, admin_user)

    tool = MaterializeOntologyRecordsTool(session_factory, project.id, user_id=admin_user.id)
    tool.set_invocation_context(_context(conversation, admin_user))
    result = await tool.execute(
        {"entities": [{"type": "email_campaign", "name": "Fall Appeal"}]}
    )

    assert result["ok"] is False
    assert "wrote nothing" in result["error"]
    assert "unknown entity type 'email_campaign'" in result["error"]


async def test_new_entity_creates_and_emits_provenance(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    """Regression: the create path still creates the entity and now also
    records agent-action provenance backing the assertion."""
    _entity_type(db_session, project, "email_campaign")
    conversation = _conversation(db_session, project, admin_user)

    tool = MaterializeOntologyRecordsTool(session_factory, project.id, user_id=admin_user.id)
    tool.set_invocation_context(_context(conversation, admin_user))
    result = await tool.execute(
        {"entities": [{"type": "email_campaign", "name": "Spring Drive"}]}
    )

    assert result["ok"] is True
    assert result["entities_created"] == 1
    assert provenance_emitted(result) is True
    entity_id = uuid.UUID(result["entities"][0]["entity_id"])
    created = db_session.get(Entity, entity_id)
    assert created is not None
    assert created.canonical_name == "Spring Drive"
    assert len(_agent_action_edges(db_session, entity_id)) == 1
