"""Provenance contract coverage for the governed ontology operation agent tools.

These tools declare ``mutation_kind() == "ontology_operation"``, so the
agent loop rejects any successful result that lacks a recorded-provenance
marker. The tests here pin the tool half of that contract: valid evidence
refs produce citation + agent-action lineage and a ``_provenance`` marker
(the same payload shape a pipeline agent-task run sends), while
evidence-free or fabricated-evidence proposals are refused before any
operation run is created.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_operation_control_tool import (
    ControlOntologyOperationTool,
)
from backend.core.agent.ontology_operation_tools import (
    MISSING_SOURCE_REFS_ERROR,
    UNRESOLVED_SOURCE_REFS_ERROR,
    ProposeOntologyOperationTool,
)
from backend.core.agent.provenance import provenance_emitted
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.assets.edges import AssetEdge
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
)

pytestmark = pytest.mark.usefixtures("acting_admin")


def _entity_type(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="church",
            display_name="Church",
            stratum="operational",
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [
                    {"name": "new", "display_name": "New"},
                    {"name": "review_sent", "display_name": "Review Sent"},
                ],
            },
        )
    )
    session.commit()


def _entity(session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name="St Mark",
        properties={"city": "Chicago"},
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _operation_type(session: Session, project: Project, admin_user):
    return create_operation_type(
        session,
        project=project,
        name="send_review",
        display_name="Send review",
        target_entity_type="church",
        parameter_schema={
            "type": "object",
            "properties": {"subject": {"type": "string"}},
        },
        allowed_source_states=["new"],
        resulting_state="review_sent",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )


def _conversation(session: Session, project: Project, admin_user) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="agent task run",
    )
    session.add(conversation)
    session.commit()
    session.refresh(conversation)
    return conversation


def _context(conversation: Conversation, tool_name: str, admin_user) -> AgentInvocationContext:
    return AgentInvocationContext(
        conversation_id=conversation.id,
        model_id="test-model",
        tool_name=tool_name,
        tool_call_id="call-1",
        turn_index=0,
        user_id=admin_user.id,
    )


def _edges_to(session: Session, run_id: uuid.UUID) -> list[AssetEdge]:
    return list(
        session.exec(
            select(AssetEdge).where(
                AssetEdge.downstream_kind == "ontology_operation",
                AssetEdge.downstream_id == run_id,
            )
        ).all()
    )


def _run_count(session: Session) -> int:
    return len(session.exec(select(OntologyOperationRun)).all())


def test_propose_records_provenance_for_task_run_shaped_payload(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    """A propose call citing a real retrieved asset (the exact payload a
    pipeline agent-task run sends) records citation + agent-action lineage
    and returns the marker the loop's provenance gate requires."""
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)

    tool = ProposeOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )
    tool.set_invocation_context(_context(conversation, tool.name(), admin_user))
    result = tool._execute_sync(
        {
            "operation_type_id": str(operation_type.id),
            "target_entity_id": str(entity.id),
            "parameters": {"subject": "Hello"},
            "source_refs": [{"kind": "entity", "id": str(entity.id)}],
        }
    )

    assert result["ok"] is True
    assert provenance_emitted(result) is True
    assert result["_provenance"]["records"] == 2
    run_id = uuid.UUID(result["operation_run"]["id"])
    run = db_session.get(OntologyOperationRun, run_id)
    assert run is not None
    assert run.source_refs == [{"kind": "entity", "id": str(entity.id)}]

    edges = _edges_to(db_session, run_id)
    by_type = {edge.edge_type: edge for edge in edges}
    assert set(by_type) == {"evidence_for", "agent_action"}
    assert by_type["evidence_for"].upstream_kind == "entity"
    assert by_type["evidence_for"].upstream_id == entity.id
    assert by_type["agent_action"].upstream_kind == "conversation"
    assert by_type["agent_action"].upstream_id == conversation.id


def test_propose_accepts_registered_operation_name(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    """operation_type_id accepts the registered active operation NAME -
    agents know names long before ids - resolved to the same definition a
    UUID call would use."""
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)

    tool = ProposeOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )
    tool.set_invocation_context(_context(conversation, tool.name(), admin_user))
    result = tool._execute_sync(
        {
            "operation_type_id": "send_review",
            "target_entity_id": str(entity.id),
            "parameters": {"subject": "Hello"},
            "source_refs": [{"kind": "entity", "id": str(entity.id)}],
        }
    )

    assert result["ok"] is True
    assert result["operation_run"]["operation_type_id"] == str(operation_type.id)


def test_propose_unknown_operation_name_lists_registered_names(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    """An unresolvable name is refused loudly: the error names the input
    and lists the project's registered operation names, and no run row is
    created."""
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    _operation_type(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)

    tool = ProposeOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )
    tool.set_invocation_context(_context(conversation, tool.name(), admin_user))
    result = tool._execute_sync(
        {
            "operation_type_id": "send_reviw",
            "target_entity_id": str(entity.id),
            "source_refs": [{"kind": "entity", "id": str(entity.id)}],
        }
    )

    assert result["ok"] is False
    assert "'send_reviw'" in result["error"]
    assert "neither a UUID nor a registered operation name" in result["error"]
    assert "send_review" in result["error"]
    assert _run_count(db_session) == 0


def test_propose_schema_documents_name_acceptance(session_factory, project: Project) -> None:
    """The schema is where the agent learns the contract: operation_type_id
    documents that registered operation names are accepted."""
    tool = ProposeOntologyOperationTool(session_factory, project.id)
    description = tool.schema()["parameters"]["properties"]["operation_type_id"]["description"]
    assert "UUID" in description
    assert "name" in description


def test_propose_rejects_evidence_free_mutation(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    """No source_refs (or refs that don't parse into the documented shape)
    means no operation run: the rejection names the required shape."""
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    prior_edge_ids = {edge.id for edge in db_session.exec(select(AssetEdge)).all()}

    tool = ProposeOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )
    tool.set_invocation_context(_context(conversation, tool.name(), admin_user))
    base_input = {
        "operation_type_id": str(operation_type.id),
        "target_entity_id": str(entity.id),
    }

    omitted = tool._execute_sync(dict(base_input))
    assert omitted == {"ok": False, "error": MISSING_SOURCE_REFS_ERROR}

    # The live-bug shape: the agent guessed a per-tool field layout the
    # contract does not define. Refs without {kind, id} parse to nothing.
    misshapen = tool._execute_sync(
        {
            **base_input,
            "source_refs": [{"document_id": str(uuid.uuid4()), "quote": "..."}],
        }
    )
    assert misshapen == {"ok": False, "error": MISSING_SOURCE_REFS_ERROR}
    assert '"kind"' in MISSING_SOURCE_REFS_ERROR
    assert '"id"' in MISSING_SOURCE_REFS_ERROR

    assert _run_count(db_session) == 0
    assert {edge.id for edge in db_session.exec(select(AssetEdge)).all()} == prior_edge_ids


def test_propose_rejects_fabricated_source_refs(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    """Well-shaped refs pointing at assets that don't exist in the project
    are unproveable: rejected with no run row and no lineage."""
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    prior_edge_ids = {edge.id for edge in db_session.exec(select(AssetEdge)).all()}

    tool = ProposeOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )
    tool.set_invocation_context(_context(conversation, tool.name(), admin_user))
    result = tool._execute_sync(
        {
            "operation_type_id": str(operation_type.id),
            "target_entity_id": str(entity.id),
            "source_refs": [{"kind": "document", "id": str(uuid.uuid4())}],
        }
    )

    assert result == {"ok": False, "error": UNRESOLVED_SOURCE_REFS_ERROR}
    assert _run_count(db_session) == 0
    assert {edge.id for edge in db_session.exec(select(AssetEdge)).all()} == prior_edge_ids


def test_propose_requires_invocation_context(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)

    tool = ProposeOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )
    result = tool._execute_sync(
        {
            "operation_type_id": str(operation_type.id),
            "target_entity_id": str(entity.id),
            "source_refs": [{"kind": "entity", "id": str(entity.id)}],
        }
    )

    assert result["ok"] is False
    assert "without an agent conversation context" in result["error"]
    assert _run_count(db_session) == 0


def test_propose_schema_documents_required_evidence_shape(
    session_factory, project: Project
) -> None:
    """The schema is where the agent learns the contract: source_refs is
    required and its description states the exact ref shape plus an example."""
    tool = ProposeOntologyOperationTool(session_factory, project.id)
    schema = tool.schema()
    params = schema["parameters"]
    assert "source_refs" in params["required"]
    source_refs = params["properties"]["source_refs"]
    assert source_refs["minItems"] == 1
    assert source_refs["items"]["required"] == ["kind", "id"]
    description = source_refs["description"]
    assert '"kind"' in description
    assert '"id"' in description
    assert "evidence_for" in description
    assert '[{"kind": "entity", "id": ' in description
    assert "source_refs" in schema["description"]


def test_control_records_agent_action_provenance(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={"subject": "Hello"},
        source_refs=[{"kind": "entity", "id": str(entity.id)}],
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()
    assert run.status == "pending_approval"

    tool = ControlOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )
    tool.set_invocation_context(_context(conversation, tool.name(), admin_user))
    result = tool._execute_sync({"operation_run_id": str(run.id), "action": "approve"})

    assert result["ok"] is True
    assert result["operation_run"]["status"] == "approved"
    assert provenance_emitted(result) is True
    assert result["_provenance"]["records"] == 1
    edges = _edges_to(db_session, run.id)
    action_edges = [edge for edge in edges if edge.edge_type == "agent_action"]
    assert len(action_edges) == 1
    assert action_edges[0].upstream_kind == "conversation"
    assert action_edges[0].upstream_id == conversation.id
    metadata = action_edges[0].edge_metadata or {}
    assert metadata["ai_provenance"]["action"] == "approve_operation"
    assert metadata["ai_provenance"]["status"] == "approved"


def test_control_requires_invocation_context(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    _entity_type(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={"subject": "Hello"},
        source_refs=[{"kind": "entity", "id": str(entity.id)}],
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()

    tool = ControlOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )
    result = tool._execute_sync({"operation_run_id": str(run.id), "action": "approve"})

    assert result["ok"] is False
    assert "without an agent conversation context" in result["error"]
    db_session.refresh(run)
    assert run.status == "pending_approval"
