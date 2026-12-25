"""Agent tools apply the canonical ``agent`` operation to every record they disclose.

An agent run reads on the governed connection of the person who started it.
Row-level security hides what that person cannot read. On top of that, the
``agent`` operation can withhold a record or one of its fields from the agent
while the same person keeps reading it in the product. A withheld record must
look exactly like a missing one in tool results, and a withheld field's value
must appear nowhere in them.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import contextmanager
from typing import Any, Iterator

import pytest
from sqlmodel import Session

from backend.core.agent.network_traversal import TraverseOntologyTool
from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.agent.ontology_workspace.query_tool import QueryOntologyWorkspaceTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections import network_graph_signature
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.record_admission import visible_ids
from backend.modules.search.agent_search import GraphAssetSearchOptions, search_graph_assets
from backend.tests.core.agent.test_network_traversal_tool import _seed_graph
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.contract

_SALARY = 987654


def _caller(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        tenant_id=user.tenant_id,
    )


@contextmanager
def _as(project: Project, user: User) -> Iterator[None]:
    """Run as the person the agent works for, as AuthorizedTool dispatch does."""
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        yield


def _entity(session: Session, project: Project, name: str, **properties: Any) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="vendor",
        canonical_name=name,
        mention_count=1,
        properties={"region": "north", **properties},
    )
    session.add(entity)
    session.flush()
    session.expunge(entity)
    return entity


@pytest.fixture
def member(db_session: Session, project: Project, normal_user: User) -> User:
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
    db_session.commit()
    return normal_user


def _query(session_factory, project: Project, user: User, **tool_input: Any) -> dict:
    tool = QueryOntologyTool(session_factory, project.id, user_id=user.id, auth_user=_caller(user))
    with _as(project, user):
        return asyncio.run(tool.execute({"limit": 50, **tool_input}))


def _names(result: dict) -> set[str]:
    return {row["name"] for row in result["entities"]}


def _person_reads(session: Session, project: Project, user: User, entity: Entity) -> bool:
    """The governed read every UI entity route performs for this person."""
    with _as(project, user):
        return entity.id in visible_ids(session, project.id, AssetKind.ENTITY, [entity.id])


def test_query_ontology_hides_agent_restricted_record_the_person_still_reads(
    db_session: Session, session_factory, project: Project, member: User
) -> None:
    open_vendor = _entity(db_session, project, "Open Vendor")
    agent_only = _entity(db_session, project, "Agent Withheld Vendor")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "entity", agent_only.id, "agent", "staff")
    db_session.commit()

    result = _query(session_factory, project, member)
    assert _names(result) == {"Open Vendor"}
    assert result["has_more"] is False
    assert "Agent Withheld Vendor" not in json.dumps(result, default=str)
    types = _query(session_factory, project, member, list_filterable_properties=True)
    assert {row["entity_type"]: row["count"] for row in types["entity_types"]} == {"vendor": 1}
    assert _person_reads(db_session, project, member, agent_only)

    grant_principal(db_session, defined, AccessPrincipal("user", str(member.id)), "staff")
    assert _names(_query(session_factory, project, member)) == {
        open_vendor.canonical_name,
        agent_only.canonical_name,
    }


def test_query_ontology_pages_never_shorten_around_withheld_records(
    db_session: Session, session_factory, project: Project, member: User
) -> None:
    defined = define_dimension(db_session, project, "team", ["staff"])
    for index in range(4):
        withheld = _entity(db_session, project, f"Withheld {index}")
        restrict_operation(db_session, defined, "entity", withheld.id, "agent", "staff")
    for index in range(3):
        _entity(db_session, project, f"Open {index}")
    db_session.commit()

    first = _query(session_factory, project, member, limit=2)
    assert len(first["entities"]) == 2 and first["has_more"] is True
    second = _query(session_factory, project, member, limit=2, offset=first["next_offset"])
    assert len(second["entities"]) == 1 and second["has_more"] is False
    assert _names(first) | _names(second) == {"Open 0", "Open 1", "Open 2"}


def test_query_ontology_removes_agent_restricted_field_value(
    db_session: Session, session_factory, project: Project, member: User
) -> None:
    vendor = _entity(db_session, project, "Salaried Vendor", salary=_SALARY)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(
        db_session, defined, "entity", vendor.id, "agent", "staff", property_name="salary"
    )
    db_session.commit()

    result = _query(session_factory, project, member)
    [row] = result["entities"]
    assert row["properties"] == {"region": "north"}
    assert str(_SALARY) not in json.dumps(result, default=str)
    assert (
        _query(session_factory, project, member, property_filters=["salary:eq:987654"])["entities"]
        == []
    )


def test_query_ontology_read_restriction_follows_entitlement(
    db_session: Session, session_factory, project: Project, member: User
) -> None:
    _entity(db_session, project, "Open Vendor")
    staff_only = _entity(db_session, project, "Staff Vendor")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, staff_only.id, "staff")
    db_session.commit()

    assert _names(_query(session_factory, project, member)) == {"Open Vendor"}
    assert not _person_reads(db_session, project, member, staff_only)
    grant_principal(db_session, defined, AccessPrincipal("user", str(member.id)), "staff")
    assert _names(_query(session_factory, project, member)) == {"Open Vendor", "Staff Vendor"}


def test_query_ontology_relationships_skip_agent_restricted_edges_and_counterparts(
    db_session: Session, session_factory, project: Project, member: User
) -> None:
    hub = _entity(db_session, project, "Hub Vendor")
    open_peer = _entity(db_session, project, "Open Peer")
    hidden_peer = _entity(db_session, project, "Hidden Peer")
    hidden_edge_peer = _entity(db_session, project, "Peer Behind Hidden Edge")
    edges = []
    for target in (open_peer, hidden_peer, hidden_edge_peer):
        edge = EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=hub.id,
            to_entity_id=target.id,
            relationship_type="supplies",
            properties={"terms": "net30", "rate": _SALARY},
        )
        db_session.add(edge)
        edges.append(edge)
    db_session.flush()
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "entity", hidden_peer.id, "agent", "staff")
    restrict_operation(db_session, defined, "relationship", edges[2].id, "agent", "staff")
    restrict_operation(
        db_session, defined, "relationship", edges[0].id, "agent", "staff", property_name="rate"
    )
    db_session.commit()

    result = _query(session_factory, project, member, name_query="Hub", include_relationships=True)
    [row] = result["entities"]
    assert [rel["id"] for rel in row["relationships"]] == [str(edges[0].id)]
    assert row["relationships"][0]["properties"] == {"terms": "net30"}
    serialized = json.dumps(result, default=str)
    assert "Hidden Peer" not in serialized
    assert "Peer Behind Hidden Edge" not in serialized
    assert str(_SALARY) not in serialized


def _traverse(session_factory, project: Project, user: User, **tool_input: Any) -> dict:
    tool = TraverseOntologyTool(session_factory, project.id, user_id=user.id)
    with _as(project, user):
        return tool._execute_sync(tool_input)


def _vendors(project: Project, *names: str) -> tuple[Entity, ...]:
    return tuple(
        Entity(
            id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="vendor",
            canonical_name=name,
            mention_count=1,
        )
        for name in names
    )


def test_traversal_never_routes_through_agent_restricted_records(
    db_session: Session, session_factory, project: Project, member: User
) -> None:
    entities = _vendors(project, "Start", "Withheld Middle", "End", "Detour", "Edge Hidden")
    graph = _seed_graph(
        db_session,
        project,
        entities=entities,
        edges=((0, 1, "ships_to"), (1, 2, "ships_to"), (0, 4, "ships_to")),
    )
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "entity", entities[1].id, "agent", "staff")
    restrict_operation(
        db_session, defined, "relationship", graph.relationships[2].id, "agent", "staff"
    )
    db_session.commit()
    with _as(project, member):
        graph.projection.graph_signature = network_graph_signature(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
    db_session.add(graph.projection)
    db_session.commit()

    result = _traverse(
        session_factory,
        project,
        member,
        start_entity_ids=[str(entities[0].id)],
        target_entity_ids=[str(entities[1].id), str(entities[2].id), str(entities[4].id)],
        direction="outbound",
    )
    serialized = json.dumps(result, default=str)
    assert result.get("paths") == [], result
    assert result["missing_target_entity_ids"] == [str(entities[1].id)]
    assert "Withheld Middle" not in serialized
    assert "Edge Hidden" not in serialized
    assert str(graph.relationships[2].id) not in serialized
    assert _person_reads(db_session, project, member, entities[1])

    hidden_start = _traverse(
        session_factory, project, member, start_entity_ids=[str(entities[1].id)]
    )
    assert hidden_start["missing_start_entity_ids"] == [str(entities[1].id)]

    grant_principal(db_session, defined, AccessPrincipal("user", str(member.id)), "staff")
    granted = _traverse(
        session_factory,
        project,
        member,
        start_entity_ids=[str(entities[0].id)],
        target_entity_ids=[str(entities[2].id)],
        direction="outbound",
    )
    assert granted["paths"][0]["node_ids"] == [str(entity.id) for entity in entities[:3]]


def test_traversal_read_restriction_follows_entitlement(
    db_session: Session, session_factory, project: Project, member: User
) -> None:
    entities = _vendors(project, "Start", "Staff Target")
    graph = _seed_graph(db_session, project, entities=entities, edges=((0, 1, "ships_to"),))
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, entities[1].id, "staff")
    db_session.commit()
    with _as(project, member):
        graph.projection.graph_signature = network_graph_signature(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
    db_session.add(graph.projection)
    db_session.commit()
    request = {
        "start_entity_ids": [str(entities[0].id)],
        "target_entity_ids": [str(entities[1].id)],
    }

    hidden = _traverse(session_factory, project, member, **request)
    assert hidden["paths"] == []
    assert "Staff Target" not in json.dumps(hidden, default=str)
    grant_principal(db_session, defined, AccessPrincipal("user", str(member.id)), "staff")
    shown = _traverse(session_factory, project, member, **request)
    assert shown["paths"][0]["steps"][0]["to"]["label"] == "Staff Target"


def _search(db_session: Session, project: Project, user: User, query: str):
    with _as(project, user):
        outcome = search_graph_assets(
            db_session,
            project_id=project.id,
            query=query,
            user_id=user.id,
            auth_user=_caller(user),
            options=GraphAssetSearchOptions(include_vector=False, include_opensearch=False),
        )
    return {(hit.kind, hit.asset_id): hit for hit in outcome.frontier}


def test_agent_search_hides_agent_restricted_records_and_fields(
    db_session: Session, project: Project, member: User
) -> None:
    open_vendor = _entity(db_session, project, "Quarry Supplies Open")
    withheld = _entity(db_session, project, "Quarry Supplies Withheld")
    salaried = _entity(db_session, project, "Granite Holdings", salary="quarrysecret")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "entity", withheld.id, "agent", "staff")
    restrict_operation(
        db_session, defined, "entity", salaried.id, "agent", "staff", property_name="salary"
    )
    db_session.commit()

    hits = _search(db_session, project, member, "Quarry Supplies")
    assert ("entity", open_vendor.id) in hits
    assert ("entity", withheld.id) not in hits
    assert ("entity", salaried.id) not in _search(db_session, project, member, "quarrysecret")
    assert _person_reads(db_session, project, member, withheld)

    grant_principal(db_session, defined, AccessPrincipal("user", str(member.id)), "staff")
    assert ("entity", withheld.id) in _search(db_session, project, member, "Quarry Supplies")
    assert ("entity", salaried.id) in _search(db_session, project, member, "quarrysecret")


def test_agent_search_read_restriction_follows_entitlement(
    db_session: Session, project: Project, member: User
) -> None:
    staff_only = _entity(db_session, project, "Basalt Staff Vendor")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, staff_only.id, "staff")
    db_session.commit()

    assert ("entity", staff_only.id) not in _search(db_session, project, member, "Basalt")
    grant_principal(db_session, defined, AccessPrincipal("user", str(member.id)), "staff")
    assert ("entity", staff_only.id) in _search(db_session, project, member, "Basalt")


def _decision(session: Session, project: Project, source: Entity, candidate: Entity) -> None:
    session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="vendor",
            pair_key=f"{source.id}:{candidate.id}",
            source_entity_id=source.id,
            candidate_entity_id=candidate.id,
            source_entity_snapshot={
                "id": str(source.id),
                "canonical_name": source.canonical_name,
                "entity_type": "vendor",
                "properties": dict(source.properties or {}),
            },
            candidate_entity_snapshot={
                "id": str(candidate.id),
                "canonical_name": candidate.canonical_name,
                "entity_type": "vendor",
                "properties": dict(candidate.properties or {}),
            },
            status="proposed",
            source_kind="identifier",
            evidence_label="tax_id",
            evidence_value="TX-1",
        )
    )


def _review_band(session_factory, project: Project, user: User) -> dict:
    tool = QueryOntologyWorkspaceTool(
        session_factory, project.id, user_id=user.id, auth_user=_caller(user)
    )
    with _as(project, user):
        return tool._execute_sync({"action": "list_resolution_decisions"})


def test_workspace_review_band_applies_the_agent_operation(
    db_session: Session, session_factory, project: Project, member: User
) -> None:
    keeper = _entity(db_session, project, "Keeper Vendor", salary=_SALARY)
    duplicate = _entity(db_session, project, "Duplicate Vendor", salary=_SALARY)
    withheld = _entity(db_session, project, "Withheld Duplicate")
    staff_only = _entity(db_session, project, "Staff Duplicate")
    _decision(db_session, project, keeper, duplicate)
    _decision(db_session, project, keeper, withheld)
    _decision(db_session, project, keeper, staff_only)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "entity", withheld.id, "agent", "staff")
    restrict_entity(db_session, defined, staff_only.id, "staff")
    restrict_operation(
        db_session, defined, "entity", keeper.id, "agent", "staff", property_name="salary"
    )
    db_session.commit()

    band = _review_band(session_factory, project, member)
    [row] = band["rows"]
    assert row["candidate_entity"]["name"] == "Duplicate Vendor"
    assert row["source_entity_snapshot"]["properties"] == {"region": "north"}
    assert row["candidate_entity_snapshot"]["properties"]["salary"] == _SALARY
    serialized = json.dumps(band, default=str)
    assert "Withheld Duplicate" not in serialized
    assert "Staff Duplicate" not in serialized
    assert _person_reads(db_session, project, member, withheld)

    grant_principal(db_session, defined, AccessPrincipal("user", str(member.id)), "staff")
    names = {
        row["candidate_entity"]["name"]
        for row in _review_band(session_factory, project, member)["rows"]
    }
    assert names == {"Duplicate Vendor", "Withheld Duplicate", "Staff Duplicate"}


def test_agent_restricted_record_stays_readable_through_the_product_api(
    db_session: Session, session_factory, client, project: Project, member: User
) -> None:
    from backend.core.auth.tokens import issue_token_pair

    withheld = _entity(db_session, project, "API Visible Vendor", salary=_SALARY)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "entity", withheld.id, "agent", "staff")
    db_session.commit()
    headers = {"Authorization": f"Bearer {issue_token_pair(member).access_token}"}

    assert _query(session_factory, project, member)["entities"] == []
    response = client.get(f"/api/ontology/entities/{withheld.id}", headers=headers)
    assert response.status_code == 200
    assert response.json()["canonical_name"] == "API Visible Vendor"
