"""The agent's query_ontology tool filters by typed properties + discovers keys."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import pytest
from sqlmodel import Session

from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.permissions import add_member
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_operation,
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_member")]


def _seed(db_session: Session, project: Project) -> None:
    for name, value_type in (("state", "string"), ("founded_year", "number")):
        db_session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                value_type=value_type,
            )
        )
    db_session.flush()
    for canonical_name, properties in (
        ("St. James", {"state": "WI", "founded_year": "1871"}),
        ("St. Paul", {"state": "MN", "founded_year": "1920"}),
    ):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="organization",
            canonical_name=canonical_name,
            aliases=[canonical_name],
            properties=properties,
            mention_count=1,
            context_summary="",
        )
        db_session.add(entity)
        db_session.flush()
        sync_entity_property_values(db_session, entity)
    db_session.commit()


def _tool(db_session: Session, project: Project, user: User) -> QueryOntologyTool:
    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield db_session

    return QueryOntologyTool(session_factory, project.id, user_id=user.id)


@pytest.mark.asyncio
async def test_property_filters_narrow_agent_results(
    db_session: Session, normal_user: User, project: Project
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed(db_session, project)
    tool = _tool(db_session, project, normal_user)

    result = await tool.execute({"property_filters": ["state:eq:WI"]})
    names = [entity["name"] for entity in result["entities"]]
    assert names == ["St. James"]

    result = await tool.execute({"property_filters": ["founded_year:between:1900:1950"]})
    names = [entity["name"] for entity in result["entities"]]
    assert names == ["St. Paul"]

    # Composes with the fuzzy name branch too.
    result = await tool.execute({"name_query": "St.", "property_filters": ["state:eq:MN"]})
    names = [entity["name"] for entity in result["entities"]]
    assert names == ["St. Paul"]


@pytest.mark.asyncio
async def test_entity_results_page_without_repeating_prior_entities(
    db_session: Session, normal_user: User, project: Project
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed(db_session, project)
    tool = _tool(db_session, project, normal_user)

    first = await tool.execute({"entity_type": "organization", "limit": 1})
    second = await tool.execute(
        {"entity_type": "organization", "limit": 1, "offset": first["next_offset"]}
    )

    assert first["has_more"] is True
    assert second["has_more"] is False
    assert first["entities"][0]["id"] != second["entities"][0]["id"]
    assert set(tool.paged_collections()) == {"entities"}


@pytest.mark.asyncio
async def test_malformed_filters_return_structured_error(
    db_session: Session, normal_user: User, project: Project
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed(db_session, project)
    tool = _tool(db_session, project, normal_user)

    result = await tool.execute({"property_filters": ["state=WI"]})
    assert "error" in result
    assert "list_filterable_properties" in result["hint"]


@pytest.mark.asyncio
async def test_list_filterable_properties_returns_real_vocabulary(
    db_session: Session, normal_user: User, project: Project
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed(db_session, project)
    tool = _tool(db_session, project, normal_user)

    result = await tool.execute({"list_filterable_properties": True})
    by_key = {entry["key"]: entry for entry in result["filterable_properties"]}
    assert by_key["state"]["value_type"] == "string"
    assert {v["value"] for v in by_key["state"]["top_values"]} == {"WI", "MN"}
    assert by_key["founded_year"]["min"] == 1871.0
    assert by_key["founded_year"]["max"] == 1920.0


@pytest.mark.asyncio
async def test_discovery_keeps_values_from_a_partially_cleared_caller(
    db_session: Session, normal_user: User, project: Project
) -> None:
    """Observed values aggregate every record, so a caller that some record is
    restricted from gets the filterable keys without their values."""
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed(db_session, project)
    hidden = _entity_named(db_session, "St. James")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "entity", hidden.id, "agent", "staff")
    db_session.commit()

    with _as(normal_user):
        result = await _tool(db_session, project, normal_user).execute(
            {"list_filterable_properties": True}
        )
    by_key = {entry["key"]: entry for entry in result["filterable_properties"]}
    assert set(by_key) == {"state", "founded_year"}
    assert all("top_values" not in entry and "min" not in entry for entry in by_key.values())
    assert "WI" not in str(result)


def _entity_named(db_session: Session, canonical_name: str) -> Entity:
    from sqlmodel import col, select

    entity = db_session.scalars(
        select(Entity).where(col(Entity.canonical_name) == canonical_name)
    ).first()
    assert entity is not None
    return entity


@contextmanager
def _as(user: User) -> Iterator[None]:
    with principal_scope(AccessPrincipal("user", str(user.id))):
        yield


def _withhold_from_agents(db_session: Session, project: Project, canonical_name: str):
    """Restrict one seeded entity for the agent operation only; reads stay open."""
    defined = define_dimension(db_session, project, "team", ["staff"])
    entity = _entity_named(db_session, canonical_name)
    restrict_operation(db_session, defined, "entity", entity.id, "agent", "staff")
    db_session.commit()
    return defined


@pytest.mark.asyncio
async def test_the_agent_tool_withholds_an_entity_restricted_for_agents(
    db_session: Session, normal_user: User, project: Project
) -> None:
    """The wiring, not the gate.

    The restriction covers only the ``agent`` operation, so the record stays
    readable by the analyst; only the model is denied. A test of the gate
    function alone would pass even if the tool never called it.
    """
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed(db_session, project)
    _withhold_from_agents(db_session, project, "St. James")
    tool = _tool(db_session, project, normal_user)

    with _as(normal_user):
        result = await tool.execute({"entity_type": "organization"})

    names = [entity["name"] for entity in result["entities"]]
    assert names == ["St. Paul"]


@pytest.mark.asyncio
async def test_a_cleared_operator_still_sees_it_through_the_agent(
    db_session: Session, normal_user: User, project: Project
) -> None:
    """The control. Without it, a tool that dropped everything would look correct."""
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed(db_session, project)
    defined = _withhold_from_agents(db_session, project, "St. James")
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    tool = _tool(db_session, project, normal_user)

    with _as(normal_user):
        result = await tool.execute({"entity_type": "organization"})

    names = sorted(entity["name"] for entity in result["entities"])
    assert names == ["St. James", "St. Paul"]


@pytest.mark.asyncio
async def test_a_withheld_entity_does_not_occupy_a_page_slot(
    db_session: Session, normal_user: User, project: Project
) -> None:
    """Excluded before the limit, so the absence is not itself the signal.

    With two entities, one withheld and a limit of 1, the caller must get the one
    visible entity and ``has_more`` must be false.
    """
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed(db_session, project)
    _withhold_from_agents(db_session, project, "St. James")
    tool = _tool(db_session, project, normal_user)

    with _as(normal_user):
        result = await tool.execute({"entity_type": "organization", "limit": 1})

    names = [entity["name"] for entity in result["entities"]]
    assert names == ["St. Paul"]
    assert result["has_more"] is False
