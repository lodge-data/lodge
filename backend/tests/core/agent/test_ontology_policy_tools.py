"""Agent ontology tools show each value only to people who may read it."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Iterator

import pytest
from sqlmodel import Session

from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.guest_access import define_dimension, grant_principal, owner_role

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_member")]


@pytest.mark.asyncio
async def test_query_ontology_tool_shows_restricted_values_only_to_cleared_users(
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        aliases=["Ada"],
        properties={"public_role": "analyst", "student_id": "S-123"},
        mention_count=1,
        context_summary="",
    )
    db_session.add(entity)
    db_session.flush()
    defined = define_dimension(db_session, project, "clearance", ["ferpa"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["ferpa"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            entity.id,
            uuid.uuid4(),
            {"student_id": requirement},
        )
    db_session.commit()

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield db_session

    tool = QueryOntologyTool(session_factory, project.id, user_id=normal_user.id)
    reader = AccessPrincipal("user", str(normal_user.id))

    with principal_scope(reader):
        result = await tool.execute({"limit": 10})
    assert result["total"] == 1
    assert result["entities"][0]["properties"] == {"public_role": "analyst"}
    assert "S-123" not in str(result)

    grant_principal(db_session, defined, reader, "ferpa")
    with principal_scope(reader):
        cleared = await tool.execute({"limit": 10})
    assert cleared["entities"][0]["properties"] == {
        "public_role": "analyst",
        "student_id": "S-123",
    }


@pytest.mark.asyncio
async def test_query_ontology_tool_relationship_expansion_is_windowed(
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
    )
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=3,
    )
    db_session.add(source)
    db_session.flush()
    for index in range(3):
        target = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=f"Lab {index}",
            mention_count=1,
        )
        db_session.add(target)
        db_session.flush()
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type="works_at",
                properties={"rank": index},
            )
        )
    db_session.commit()

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield db_session

    tool = QueryOntologyTool(session_factory, project.id, user_id=normal_user.id)

    result = await tool.execute(
        {
            "name_query": "Ada",
            "limit": 1,
            "include_relationships": True,
            "relationship_limit": 2,
        }
    )

    entity = result["entities"][0]
    assert len(entity["relationships"]) == 2
    assert entity["relationships_window"] == {
        "limit": 2,
        "returned": 2,
        "has_more": True,
        "total": 3,
    }
    assert all("entity_name" in relationship for relationship in entity["relationships"])

    fallback_result = await tool.execute(
        {
            "name_query": "Ada",
            "limit": "bad",
            "include_relationships": True,
            "relationship_limit": "bad",
        }
    )

    fallback_entity = fallback_result["entities"][0]
    assert len(fallback_entity["relationships"]) == 3
    assert fallback_entity["relationships_window"] == {
        "limit": 10,
        "returned": 3,
        "has_more": False,
        "total": 3,
    }
