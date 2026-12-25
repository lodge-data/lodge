"""Relationship, timeline, proposal, region and resolution-tool reads under canonical access.

Each reader here used to apply subject scopes, marking assignments and
legacy ontology policy blocks itself. They now rely on row-level security for
reads and the canonical operation requirements for every other operation (and
for ``embed`` under a public read). Every restriction below is configured as an
access tuple, a protected-value rule or an operation contribution, exactly as
the rules engine writes them.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import branch_scope_sql_params
from backend.core.ontology.registry.resolution_tools import GetEntityProfileTool
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_PROFILE_FACT,
    GRAPH_FACT_KIND_RELATIONSHIP,
    OntologyGraphFactProposal,
)
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.geo.containment import (
    region_candidates,
)
from backend.modules.ontology.graph_facts.redaction import proposals_to_redacted_dicts
from backend.modules.ontology.read_models.entity_timeline import (
    read_entity_relationship_timeline,
)
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_window_for_entity,
    relationship_read_model_windows_for_entities,
)
from backend.modules.ontology.read_models.service import relationship_read_model
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.support.geo_seed_helpers import bind_facility_type, place_facility
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
    restrict_record,
)

pytestmark = pytest.mark.integration


def _entity(
    session: Session, project: Project, name: str, properties: dict[str, Any] | None = None
) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="coach",
        canonical_name=name,
        mention_count=1,
        properties=properties or {},
    )
    session.add(entity)
    session.flush()
    return entity


def _edge(
    session: Session,
    project: Project,
    source: Entity,
    target: Entity,
    *,
    properties: dict[str, Any] | None = None,
    valid_from: Any = None,
    valid_to: Any = None,
) -> EntityRelationship:
    edge = EntityRelationship(
        project_id=project.id,
        tenant_id=project.tenant_id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="mentored",
        properties=properties or {},
        valid_from=valid_from,
        valid_to=valid_to,
    )
    session.add(edge)
    session.flush()
    return edge


def _protect_property(
    session: Session, defined: AthleteKeys, kind: AssetKind, target: uuid.UUID, name: str
) -> None:
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["staff"]}))})
    )
    with owner_role(session):
        set_rule_properties(
            session, defined.project_id, kind, target, uuid.uuid4(), {name: requirement}
        )

    # Moving a value into protected storage holds the record for the governance
    # worker; run it on this transaction, as the system role, as production does.
    @contextmanager
    def system_session() -> Iterator[Session]:
        with owner_role(session):
            yield session

    drain(system_session)  # type: ignore[arg-type]


class _World:
    def __init__(self, session: Session, project: Project, user: User) -> None:
        self.session = session
        self.project = project
        self.reader = AccessPrincipal("user", str(user.id))
        self.defined = define_dimension(session, project, "team", ["staff", "other"])

    def as_reader(self) -> Any:
        class _Scope:
            def __enter__(scope) -> None:
                scope._tenant = tenant_scope(self.project.tenant_id)
                scope._principal = principal_scope(self.reader)
                scope._tenant.__enter__()
                scope._principal.__enter__()

            def __exit__(scope, *exc: Any) -> None:
                scope._principal.__exit__(*exc)
                scope._tenant.__exit__(*exc)

        return _Scope()

    def grant(self, *values: str) -> None:
        grant_principal(self.session, self.defined, self.reader, *values)


@pytest.fixture
def world(db_session: Session, project: Project) -> _World:
    # A member of the project's tenant, as every production reader is.
    reader = User(
        tenant_id=project.tenant_id,
        email=f"reader-{uuid.uuid4().hex}@example.test",
        display_name="Reader",
    )
    db_session.add(reader)
    db_session.flush()
    with owner_role(db_session):
        add_member(
            db_session,
            project_id=project.id,
            user_id=reader.id,
            role="viewer",
            tenant_id=project.tenant_id,
        )
    return _World(db_session, project, reader)


def _window_ids(session: Session, entity: Entity, **kwargs: Any) -> tuple[set[str], int]:
    window = relationship_read_model_window_for_entity(session, entity.id, **kwargs)
    return {row["id"] for row in window.rows}, window.total


def test_window_withholds_edges_to_unreadable_endpoints_and_restricted_edges(
    world: _World,
) -> None:
    session, project = world.session, world.project
    hub = _entity(session, project, "Hub")
    open_peer = _entity(session, project, "Open peer")
    staff_peer = _entity(session, project, "Staff peer")
    restricted_peer = _entity(session, project, "Restricted-edge peer")
    open_edge = _edge(session, project, hub, open_peer)
    endpoint_edge = _edge(session, project, hub, staff_peer)
    restricted_edge = _edge(session, project, hub, restricted_peer)
    restrict_entity(session, world.defined, staff_peer.id, "staff")
    restrict_record(session, world.defined, "entity_relationships", restricted_edge.id, "staff")

    with world.as_reader():
        ids, total = _window_ids(session, hub)
    assert ids == {str(open_edge.id)} and total == 1

    world.grant("staff")
    with world.as_reader():
        ids, total = _window_ids(session, hub)
    assert ids == {str(open_edge.id), str(endpoint_edge.id), str(restricted_edge.id)}
    assert total == 3


def test_agent_only_restrictions_leave_reads_alone_and_close_the_agent_window(
    world: _World,
) -> None:
    session, project = world.session, world.project
    hub = _entity(session, project, "Hub")
    peer = _entity(session, project, "Peer")
    agent_peer = _entity(session, project, "Agent-restricted peer")
    plain = _edge(session, project, hub, peer)
    agent_edge = _edge(session, project, hub, peer)
    via_endpoint = _edge(session, project, hub, agent_peer)
    restrict_operation(session, world.defined, "relationship", agent_edge.id, "agent", "other")
    restrict_operation(session, world.defined, "entity", agent_peer.id, "agent", "other")

    with world.as_reader():
        read_ids, read_total = _window_ids(session, hub)
        agent_ids, agent_total = _window_ids(session, hub, operation="agent")
        batch = relationship_read_model_windows_for_entities(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[hub.id],
            limit_per_entity=10,
            operation="agent",
        )
    assert read_ids == {str(plain.id), str(agent_edge.id), str(via_endpoint.id)}
    assert read_total == 3
    assert agent_ids == {str(plain.id)} and agent_total == 1
    assert {row["id"] for row in batch[hub.id].rows} == {str(plain.id)}
    assert batch[hub.id].total == 1

    world.grant("other")
    with world.as_reader():
        agent_ids, agent_total = _window_ids(session, hub, operation="agent")
    assert agent_ids == {str(plain.id), str(agent_edge.id), str(via_endpoint.id)}
    assert agent_total == 3


def test_edge_properties_follow_protected_values_and_agent_field_restrictions(
    world: _World,
) -> None:
    """Each edge carries only its own restrictions, whatever the window order."""

    session, project = world.session, world.project
    hub = _entity(session, project, "Hub")
    peer = _entity(session, project, "Peer")
    edge = _edge(session, project, hub, peer, properties={"fee": 100, "notes": "n", "role": "r"})
    open_edge = _edge(session, project, peer, hub, properties={"fee": 7, "notes": "o"})
    _protect_property(session, world.defined, AssetKind.RELATIONSHIP, edge.id, "fee")
    restrict_operation(
        session, world.defined, "relationship", edge.id, "agent", "other", property_name="notes"
    )
    session.expire_all()

    def rows(operation: str) -> dict[str, dict[str, Any]]:
        with world.as_reader():
            window = relationship_read_model_window_for_entity(
                session,
                hub.id,
                operation=operation,  # type: ignore[arg-type]
            )
        return {row["id"]: row["properties"] for row in window.rows}

    read, agent = rows("read"), rows("agent")
    assert read[str(edge.id)] == {"notes": "n", "role": "r"}
    assert agent[str(edge.id)] == {"role": "r"}
    assert read[str(open_edge.id)] == agent[str(open_edge.id)] == {"fee": 7, "notes": "o"}

    world.grant("staff", "other")
    session.expire_all()
    read, agent = rows("read"), rows("agent")
    assert read[str(edge.id)] == agent[str(edge.id)] == {"fee": 100, "notes": "n", "role": "r"}
    assert read[str(open_edge.id)] == {"fee": 7, "notes": "o"}


def test_relationship_detail_requires_embed_only_under_public_disclosure(world: _World) -> None:
    session, project = world.session, world.project
    edge = _edge(session, project, _entity(session, project, "A"), _entity(session, project, "B"))
    restrict_operation(session, world.defined, "relationship", edge.id, "embed", "other")

    with world.as_reader():
        signed_in = relationship_read_model(session, edge)
        with public_disclosure():
            public = relationship_read_model(session, edge)
    assert signed_in is not None and signed_in["id"] == str(edge.id)
    assert public is None


def test_timeline_places_only_edges_the_caller_can_read(world: _World) -> None:
    from datetime import UTC, datetime

    session, project = world.session, world.project
    hub = _entity(session, project, "Hub")
    open_peer = _entity(session, project, "Open")
    staff_peer = _entity(session, project, "Staff")
    when = datetime(2020, 1, 1, tzinfo=UTC)
    _edge(session, project, hub, open_peer, valid_from=when, valid_to=when)
    _edge(session, project, hub, staff_peer, valid_from=when, valid_to=when)
    restrict_entity(session, world.defined, staff_peer.id, "staff")

    def labels() -> set[str]:
        with world.as_reader():
            timeline = read_entity_relationship_timeline(session, hub)
        return {a.label for lane in timeline.lanes for a in lane.annotations}

    assert labels() == {"Open"}
    world.grant("staff")
    assert labels() == {"Open", "Staff"}


def test_region_candidates_count_only_readable_and_embeddable_placements(
    world: _World,
) -> None:
    session, project = world.session, world.project
    bind_facility_type(session, project)
    placed = {
        name: place_facility(session, project, name, lon=-86.58, lat=34.73)
        for name in ("Open", "Staff", "Embed")
    }
    restrict_entity(session, world.defined, placed["Staff"].id, "staff")
    restrict_operation(session, world.defined, "entity", placed["Embed"].id, "embed", "other")

    def candidates() -> set[uuid.UUID]:
        params = {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "min_mention_count": 0,
            "min_lon": -87.0,
            "min_lat": 34.0,
            "max_lon": -86.0,
            "max_lat": 35.0,
            "candidate_limit": 100,
            **branch_scope_sql_params(),
        }
        rows = region_candidates(session, params, entity_type_filter=False)
        return {row["entity_id"] for row in rows}

    with world.as_reader():
        signed_in = candidates()
        with public_disclosure():
            public = candidates()
    assert signed_in == {placed["Open"].id, placed["Embed"].id}
    assert public == {placed["Open"].id}
    world.grant("staff")
    with world.as_reader():
        assert placed["Staff"].id in candidates()


def _proposal(
    project: Project,
    *,
    relationship: EntityRelationship | None = None,
    entity: Entity | None = None,
    property_name: str | None = None,
    properties: dict[str, Any] | None = None,
) -> OntologyGraphFactProposal:
    if relationship is not None:
        return OntologyGraphFactProposal(
            project_id=project.id,
            tenant_id=project.tenant_id,
            fact_kind=GRAPH_FACT_KIND_RELATIONSHIP,
            relationship_id=relationship.id,
            from_entity_id=relationship.from_entity_id,
            to_entity_id=relationship.to_entity_id,
            relationship_type=relationship.relationship_type,
            proposed_payload={"properties": properties or {}},
            current_payload={"properties": properties or {}},
        )
    assert entity is not None
    return OntologyGraphFactProposal(
        project_id=project.id,
        tenant_id=project.tenant_id,
        fact_kind=GRAPH_FACT_KIND_PROFILE_FACT,
        target_entity_id=entity.id,
        property_name=property_name,
        proposed_value="proposed",
        current_value="current",
        proposed_payload={"properties": {property_name: "proposed"}},
    )


def test_fact_proposals_withhold_values_the_caller_cannot_read_or_use(world: _World) -> None:
    session, project = world.session, world.project
    a, b = _entity(session, project, "A"), _entity(session, project, "B")
    hidden_edge = _edge(session, project, a, b, properties={"fee": 1})
    agent_edge = _edge(session, project, b, a, properties={"fee": 2, "role": "x"})
    person = _entity(session, project, "Person", {"salary": 3, "title": "t"})
    restrict_record(session, world.defined, "entity_relationships", hidden_edge.id, "staff")
    restrict_operation(
        session, world.defined, "relationship", agent_edge.id, "agent", "other", property_name="fee"
    )
    proposals = [
        _proposal(project, relationship=hidden_edge, properties={"fee": 1}),
        _proposal(project, relationship=agent_edge, properties={"fee": 2, "role": "x"}),
        _proposal(project, entity=person, property_name="salary"),
        _proposal(project, entity=person, property_name="title"),
    ]

    _protect_property(session, world.defined, AssetKind.ENTITY, person.id, "salary")

    with world.as_reader():
        read = proposals_to_redacted_dicts(session, proposals)
        agent = proposals_to_redacted_dicts(session, proposals, operation="agent")
    assert read[0]["proposed_payload"]["properties"] == {}
    assert read[0]["current_payload"]["properties"] == {}
    assert read[1]["proposed_payload"]["properties"] == {"fee": 2, "role": "x"}
    assert agent[1]["proposed_payload"]["properties"] == {"role": "x"}
    assert read[2]["proposed_value"] is None and read[2]["current_value"] is None
    assert read[2]["proposed_payload"]["properties"] == {}
    assert read[3]["proposed_value"] == "proposed"

    world.grant("staff", "other")
    with world.as_reader():
        read = proposals_to_redacted_dicts(session, proposals)
        agent = proposals_to_redacted_dicts(session, proposals, operation="agent")
    assert read[0]["proposed_payload"]["properties"] == {"fee": 1}
    assert agent[1]["proposed_payload"]["properties"] == {"fee": 2, "role": "x"}
    assert read[2]["proposed_value"] == "proposed"


def _profile(session: Session, project: Project, entity: Entity) -> dict[str, Any]:
    import asyncio

    tool = GetEntityProfileTool(lambda: nullcontext(session), project.id)
    return asyncio.run(tool.execute({"entity_id": str(entity.id)}))


def test_resolution_profile_tool_applies_the_agent_operation(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from backend.workers import access_context

    session, project = world.session, world.project
    open_record = _entity(session, project, "Open", {"title": "coach", "notes": "private"})
    agent_record = _entity(session, project, "Not for models", {"title": "x"})
    restrict_operation(
        session, world.defined, "entity", open_record.id, "agent", "other", property_name="notes"
    )
    restrict_operation(session, world.defined, "entity", agent_record.id, "agent", "other")

    with world.as_reader():
        governed = _profile(session, project, open_record)
        refused = _profile(session, project, agent_record)
    assert governed["properties"].get("title") == "coach"
    assert "notes" not in governed["properties"]
    assert refused == {"error": "Entity not found"}

    # The ingest agent runs in an explicit system worker scope, which holds no grant.
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    with owner_role(session), principal_scope(None), access_context.scheduler_access_scope():
        system = _profile(session, project, open_record)
        system_refused = _profile(session, project, agent_record)
    assert "notes" not in system["properties"] and system["properties"].get("title") == "coach"
    assert system_refused == {"error": "Entity not found"}

    world.grant("other")
    with world.as_reader():
        governed = _profile(session, project, open_record)
    assert governed["properties"].get("notes") == "private"


def test_a_proposal_for_a_new_edge_keeps_the_proposers_values(world: _World) -> None:
    session, project = world.session, world.project
    a, b, other = (_entity(session, project, name) for name in ("A", "B", "Other"))
    unrelated = _edge(session, project, a, other, properties={"fee": 9})
    restrict_record(session, world.defined, "entity_relationships", unrelated.id, "staff")
    proposal = OntologyGraphFactProposal(
        project_id=project.id,
        tenant_id=project.tenant_id,
        fact_kind=GRAPH_FACT_KIND_RELATIONSHIP,
        from_entity_id=a.id,
        to_entity_id=b.id,
        relationship_type="mentored",
        proposed_payload={"properties": {"fee": 1}},
    )
    with world.as_reader():
        (rendered,) = proposals_to_redacted_dicts(session, [proposal])
    assert rendered["proposed_payload"]["properties"] == {"fee": 1}
