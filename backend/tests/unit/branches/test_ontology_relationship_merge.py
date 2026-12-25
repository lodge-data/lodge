"""Tests for governed exact duplicate relationship merges."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_correction_tool import CorrectOntologyRecordsTool
from backend.core.auth.base import AuthUser
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.asyncio


def _entity(
    session: Session,
    project: Project,
    name: str,
) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name=name,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _auth(user) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=DEFAULT_TEST_TENANT_ID,
    )


def _context(
    session: Session,
    project: Project,
    admin_user,
) -> AgentInvocationContext:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="relationship correction",
    )
    session.add(conversation)
    session.commit()
    session.refresh(conversation)
    return AgentInvocationContext(
        conversation_id=conversation.id,
        model_id="test-model",
        tool_name="correct_ontology_records",
        tool_call_id="relationship-correction-1",
        turn_index=0,
        user_id=admin_user.id,
    )


@pytest.mark.usefixtures("acting_admin")
async def test_exact_duplicate_relationship_merge_preserves_evidence(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _entity(db_session, project, "Source")
    target = _entity(db_session, project, "Target")
    keeper = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="operates",
        properties={"evidence_value": "Source Inc."},
        source_locator={"source_value": "Source Inc."},
    )
    victim = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="operates",
        properties={"evidence_value": "Source Inc"},
        source_locator={"source_value": "Source Inc"},
    )
    db_session.add_all([keeper, victim])
    db_session.commit()
    db_session.refresh(keeper)
    db_session.refresh(victim)
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.network_graph_projection."
        "refresh_network_projection_after_write",
        lambda *_args, **_kwargs: None,
    )
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth(admin_user),
    )
    tool.set_invocation_context(_context(db_session, project, admin_user))

    result = await tool.execute(
        {
            "relationship_merges": [
                {
                    "keeper_relationship_id": str(keeper.id),
                    "victim_relationship_id": str(victim.id),
                    "evidence": (
                        "Exact endpoints and relationship type became duplicated "
                        "after entity resolution."
                    ),
                }
            ]
        }
    )

    assert result["ok"] is True
    assert result["corrections_applied"] == 1
    assert db_session.get(EntityRelationship, victim.id) is None
    db_session.refresh(keeper)
    assert keeper.properties["merged_property_values"]["evidence_value"] == [
        "Source Inc.",
        "Source Inc",
    ]
    assert keeper.properties["merged_relationship_ids"] == [str(victim.id)]
    assert [
        source["source_locator"] for source in keeper.properties["relationship_merge_sources"]
    ] == [
        {"source_value": "Source Inc."},
        {"source_value": "Source Inc"},
    ]


@pytest.mark.usefixtures("acting_admin")
async def test_relationship_merge_rejects_nonduplicate_edges_atomically(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    source = _entity(db_session, project, "Source")
    first_target = _entity(db_session, project, "First target")
    second_target = _entity(db_session, project, "Second target")
    first = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=first_target.id,
        relationship_type="operates",
    )
    second = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=second_target.id,
        relationship_type="operates",
    )
    db_session.add_all([first, second])
    db_session.commit()
    db_session.refresh(first)
    db_session.refresh(second)
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth(admin_user),
    )

    result = await tool.execute(
        {
            "relationship_merges": [
                {
                    "keeper_relationship_id": str(first.id),
                    "victim_relationship_id": str(second.id),
                    "evidence": "These are not actually duplicate endpoints.",
                }
            ]
        }
    )

    assert result["ok"] is False
    assert "exact duplicate endpoints, type, and test scope" in result["error"]
    assert db_session.get(EntityRelationship, first.id) is not None
    assert db_session.get(EntityRelationship, second.id) is not None
