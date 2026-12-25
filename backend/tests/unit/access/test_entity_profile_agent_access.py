"""Agent profile inputs obey live read and model-specific field admission."""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlmodel import Session

from backend.core.ontology.resolution.tools import GetEntityProfileTool
from backend.models.access.users import User
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.service import update_entity_profile_overrides
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.support.guest_access import define_dimension, restrict_operation
from backend.tests.unit.ontology.test_entity_profile_materializer import _entity, _settle

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reader(project, admin_user):
    with _as(project, admin_user):
        yield


def test_agent_profile_tool_returns_consolidated_profile(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    entity = _entity(db_session, project)
    update_entity_profile_overrides(
        db_session,
        entity,
        actor_id=admin_user.id,
        authority="system",
        display_name="Acme Holdings",
        summary="User curated agent profile",
        properties={"region": "Central"},
    )
    db_session.flush()

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield db_session

    payload = GetEntityProfileTool(session_factory, project.id)._execute_sync(
        {"entity_id": str(entity.id)}
    )

    assert payload["name"] == "Acme Holdings"
    assert payload["context_summary"] == "User curated agent profile"
    assert payload["properties"]["region"] == "Central"
    assert payload["profile"]["display_name"] == "Acme Holdings"
    assert "properties.region" in payload["profile"]["user_edits"]["fields"]


@pytest.mark.parametrize("operation", ["agent", "read"])
def test_agent_profile_tool_withholds_protected_properties_from_the_model(
    db_session: Session, project: Project, operation: str
) -> None:
    entity = _entity(db_session, project)
    entity.properties = {**(entity.properties or {}), "salary": "187654"}
    db_session.add(entity)
    db_session.flush()
    keys = define_dimension(db_session, project, "profile-model", ["staff"])
    if operation == "agent":
        restrict_operation(
            db_session, keys, "entity", entity.id, "agent", "staff", property_name="salary"
        )
    else:
        from backend.tests.support.protected_values import protect_property

        protect_property(db_session, keys, entity.id, "salary", "staff")
    _settle(db_session)

    @contextmanager
    def session_factory():
        yield db_session

    tool = GetEntityProfileTool(session_factory, project.id, generate_llm_summary=False)
    payload = tool._execute_sync({"entity_id": str(entity.id)})
    if operation == "read":
        assert payload == {"error": "Entity not found"}
    else:
        assert "salary" not in payload["properties"], payload
        assert payload["properties"]["region"] == "Midwest"
    assert "187654" not in repr(payload)


def test_agent_profile_tool_relationships_are_windowed(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    for index in range(4):
        target = _entity(db_session, project, name=f"Target {index}")
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=entity.id,
                to_entity_id=target.id,
                relationship_type="works_with",
                properties={"rank": index},
            )
        )
    db_session.commit()

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield db_session

    tool = GetEntityProfileTool(session_factory, project.id, generate_llm_summary=False)
    payload = tool._execute_sync(
        {
            "entity_id": str(entity.id),
            "relationship_limit": 2,
        }
    )

    assert len(payload["relationships"]) == 2
    assert payload["relationships_window"] == {
        "limit": 2,
        "returned": 2,
        "has_more": True,
        "total": 4,
    }

    fallback = tool._execute_sync(
        {
            "entity_id": str(entity.id),
            "relationship_limit": "bad",
        }
    )

    assert len(fallback["relationships"]) == 4
    assert fallback["relationships_window"] == {
        "limit": 25,
        "returned": 4,
        "has_more": False,
        "total": 4,
    }
