from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.ontology_operation_runtime import (
    dispatch_ontology_operation_node,
)
from backend.modules.managed_pipelines.ontology_query_filters import (
    parse_linked_to,
    parse_query_property_filters,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.tests.support.pipeline_writebacks import _persist_notification_run

pytestmark = pytest.mark.usefixtures("acting_admin")


def _entity(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    name: str,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties={},
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _property_row(
    session: Session,
    project: Project,
    entity: Entity,
    *,
    name: str,
    value: str,
) -> None:
    session.add(
        OntologyPropertyValue(
            tenant_id=project.tenant_id,
            project_id=project.id,
            target_kind="entity",
            entity_id=entity.id,
            property_name=name,
            value_type="string",
            raw_text=value,
            value_text=value,
        )
    )
    session.commit()


def _edge(
    session: Session,
    project: Project,
    *,
    from_entity: Entity,
    to_entity: Entity,
    relationship_type: str,
) -> None:
    session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=from_entity.id,
            to_entity_id=to_entity.id,
            relationship_type=relationship_type,
        )
    )
    session.commit()


def _dispatch_query(
    session: Session,
    project: Project,
    config: dict,
) -> ManagedPipelineRunNode:
    # The export seals its source evidence against a real run's node.
    run_node = _persist_notification_run(session, project, config={})
    run_node.node_key = "select_entities"
    run_node.node_type = "ontology_query"
    session.add(run_node)
    session.commit()
    definition_node = ExecutionNode(
        node_key="select_entities",
        node_type="ontology_query",
        config=config,
        dependencies=[],
        enabled=True,
    )
    dispatch_ontology_operation_node(
        session,
        project=project,
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={"select_entities": run_node},
        # An export reads as its initiating actor; the project owner here.
        actor_id=project.owner_id,
        now=datetime.now(timezone.utc),
    )
    return run_node


def test_query_node_property_and_relationship_filters_select_exact_bundle(
    db_session: Session,
    project: Project,
) -> None:
    employer = _entity(db_session, project, entity_type="organization", name="Acme Corp")
    matching = _entity(db_session, project, entity_type="person", name="Ada Match")
    _property_row(db_session, project, matching, name="email", value="ada@example.com")
    _edge(
        db_session,
        project,
        from_entity=matching,
        to_entity=employer,
        relationship_type="employed_by",
    )
    no_email = _entity(db_session, project, entity_type="person", name="Bob NoEmail")
    _edge(
        db_session,
        project,
        from_entity=no_email,
        to_entity=employer,
        relationship_type="employed_by",
    )
    unlinked = _entity(db_session, project, entity_type="person", name="Cam Unlinked")
    _property_row(db_session, project, unlinked, name="email", value="cam@example.com")
    wrong_edge_type = _entity(db_session, project, entity_type="person", name="Dee WrongEdge")
    _property_row(db_session, project, wrong_edge_type, name="email", value="dee@example.com")
    _edge(
        db_session,
        project,
        from_entity=wrong_edge_type,
        to_entity=employer,
        relationship_type="advises",
    )

    run_node = _dispatch_query(
        db_session,
        project,
        {
            "entity_type": "person",
            "property_filters": ["email:exists"],
            "linked_to": {
                "relationship_type": "employed_by",
                "target_entity_type": "organization",
                "direction": "outgoing",
            },
            "include_operations": False,
        },
    )

    assert run_node.status == "succeeded"
    rows = run_node.output_assets[0]["rows"]
    assert [row["entity_id"] for row in rows] == [str(matching.id)]
    assert rows[0]["canonical_name"] == "Ada Match"


def test_query_node_linked_to_direction_variants(
    db_session: Session,
    project: Project,
) -> None:
    hub = _entity(db_session, project, entity_type="organization", name="Hub Org")
    outbound = _entity(db_session, project, entity_type="person", name="Outbound Person")
    inbound = _entity(db_session, project, entity_type="person", name="Inbound Person")
    _edge(
        db_session,
        project,
        from_entity=outbound,
        to_entity=hub,
        relationship_type="member_of",
    )
    _edge(
        db_session,
        project,
        from_entity=hub,
        to_entity=inbound,
        relationship_type="member_of",
    )

    outgoing_rows = _dispatch_query(
        db_session,
        project,
        {
            "entity_type": "person",
            "linked_to": {"relationship_type": "member_of", "direction": "outgoing"},
            "include_operations": False,
        },
    ).output_assets[0]["rows"]
    incoming_rows = _dispatch_query(
        db_session,
        project,
        {
            "entity_type": "person",
            "linked_to": {"relationship_type": "member_of", "direction": "incoming"},
            "include_operations": False,
        },
    ).output_assets[0]["rows"]
    either_rows = _dispatch_query(
        db_session,
        project,
        {
            "entity_type": "person",
            "linked_to": {"relationship_type": "member_of", "direction": "either"},
            "include_operations": False,
        },
    ).output_assets[0]["rows"]

    assert {row["entity_id"] for row in outgoing_rows} == {str(outbound.id)}
    assert {row["entity_id"] for row in incoming_rows} == {str(inbound.id)}
    assert {row["entity_id"] for row in either_rows} == {str(outbound.id), str(inbound.id)}


def test_query_node_typed_property_value_filter(
    db_session: Session,
    project: Project,
) -> None:
    match = _entity(db_session, project, entity_type="organization", name="Region Match")
    _property_row(db_session, project, match, name="region", value="midwest")
    other = _entity(db_session, project, entity_type="organization", name="Region Other")
    _property_row(db_session, project, other, name="region", value="coastal")

    rows = _dispatch_query(
        db_session,
        project,
        {
            "entity_type": "organization",
            "property_filters": ["region:eq:midwest"],
            "include_operations": False,
        },
    ).output_assets[0]["rows"]

    assert [row["entity_id"] for row in rows] == [str(match.id)]


def test_query_node_config_grammar_is_validated() -> None:
    with pytest.raises(ManagedPipelineValidationError, match="invalid property_filters"):
        parse_query_property_filters(["email"])
    with pytest.raises(ManagedPipelineValidationError, match="must be a list"):
        parse_query_property_filters("email:exists")
    with pytest.raises(ManagedPipelineValidationError, match="direction"):
        parse_linked_to({"relationship_type": "member_of", "direction": "sideways"})
    with pytest.raises(
        ManagedPipelineValidationError,
        match="relationship_type, target_entity_type, or target_entity_id",
    ):
        parse_linked_to({"direction": "either"})
    assert parse_linked_to(None) is None
    assert parse_query_property_filters(None) == []


def _object_state(
    session: Session,
    project: Project,
    entity: Entity,
    state: str,
) -> None:
    from backend.models.knowledge.ontology_operations import OntologyObjectState

    session.add(
        OntologyObjectState(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type=entity.entity_type,
            state=state,
        )
    )
    session.commit()


def test_query_node_linked_to_target_object_state(
    db_session: Session,
    project: Project,
) -> None:
    """'Shipments carried_on a route whose state is uncovered' selects
    only the loads on the uncovered route: covered routes and routes
    with no state row are both excluded for op=is."""
    uncovered = _entity(db_session, project, entity_type="route", name="Route Southwest")
    _object_state(db_session, project, uncovered, "uncovered")
    covered = _entity(db_session, project, entity_type="route", name="Route Lakeshore")
    _object_state(db_session, project, covered, "covered")
    stateless = _entity(db_session, project, entity_type="route", name="Route Driftless")

    at_risk = _entity(db_session, project, entity_type="shipment", name="Load 8841")
    _edge(
        db_session,
        project,
        from_entity=at_risk,
        to_entity=uncovered,
        relationship_type="carried_on",
    )
    fine = _entity(db_session, project, entity_type="shipment", name="Load 8102")
    _edge(db_session, project, from_entity=fine, to_entity=covered, relationship_type="carried_on")
    unknown = _entity(db_session, project, entity_type="shipment", name="Load 8109")
    _edge(
        db_session,
        project,
        from_entity=unknown,
        to_entity=stateless,
        relationship_type="carried_on",
    )

    run_node = _dispatch_query(
        db_session,
        project,
        {
            "entity_types": ["shipment"],
            "linked_to": {
                "relationship_type": "carried_on",
                "target_entity_type": "route",
                "direction": "outgoing",
                "target_object_state": {"op": "is", "values": ["uncovered"]},
            },
            "include_operations": False,
        },
    )

    assert run_node.status == "succeeded"
    rows = run_node.output_assets[0]["rows"]
    assert [row["canonical_name"] for row in rows] == ["Load 8841"]


def test_query_node_linked_to_target_state_is_not_and_has_ops(
    db_session: Session,
    project: Project,
) -> None:
    uncovered = _entity(db_session, project, entity_type="route", name="R1")
    _object_state(db_session, project, uncovered, "uncovered")
    stateless = _entity(db_session, project, entity_type="route", name="R2")

    s1 = _entity(db_session, project, entity_type="shipment", name="S-on-uncovered")
    _edge(db_session, project, from_entity=s1, to_entity=uncovered, relationship_type="carried_on")
    s2 = _entity(db_session, project, entity_type="shipment", name="S-on-stateless")
    _edge(db_session, project, from_entity=s2, to_entity=stateless, relationship_type="carried_on")

    def names(config_state):
        run_node = _dispatch_query(
            db_session,
            project,
            {
                "entity_types": ["shipment"],
                "linked_to": {
                    "relationship_type": "carried_on",
                    "target_entity_type": "route",
                    "direction": "outgoing",
                    "target_object_state": config_state,
                },
                "include_operations": False,
            },
        )
        assert run_node.status == "succeeded"
        return sorted(row["canonical_name"] for row in run_node.output_assets[0]["rows"])

    # is_not: linked route has no 'uncovered' state row (stateless counts).
    assert names({"op": "is_not", "values": ["uncovered"]}) == ["S-on-stateless"]
    # has_any / has_none on the linked endpoint.
    assert names({"op": "has_any", "values": []}) == ["S-on-uncovered"]
    assert names({"op": "has_none", "values": []}) == ["S-on-stateless"]


def test_query_node_linked_to_target_state_grammar_is_validated() -> None:
    with pytest.raises(ManagedPipelineValidationError, match="target_object_state invalid"):
        parse_linked_to(
            {
                "relationship_type": "carried_on",
                "target_object_state": {"op": "sideways", "values": ["x"]},
            }
        )
    with pytest.raises(ManagedPipelineValidationError, match="target_object_state invalid"):
        parse_linked_to(
            {
                "relationship_type": "carried_on",
                "target_object_state": {"op": "is", "values": []},
            }
        )
    spec = parse_linked_to(
        {
            "relationship_type": "carried_on",
            "target_object_state": {"op": "is", "values": ["uncovered"]},
        }
    )
    assert spec is not None and spec.target_object_state is not None
    assert spec.target_object_state.op == "is"


def _dispatch_query_as(
    session: Session, project: Project, config: dict, actor_id: uuid.UUID | None
) -> ManagedPipelineRunNode:
    """``_dispatch_query`` with an explicit initiating principal."""
    run_node = ManagedPipelineRunNode(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="select_entities",
        node_type="ontology_query",
    )
    dispatch_ontology_operation_node(
        session,
        project=project,
        definition_node=ExecutionNode(
            node_key="select_entities",
            node_type="ontology_query",
            config=config,
            dependencies=[],
            enabled=True,
        ),
        run_node=run_node,
        run_nodes={"select_entities": run_node},
        actor_id=actor_id,
        now=datetime.now(timezone.utc),
    )
    session.expunge(run_node)
    return run_node


def _rows(run_node: ManagedPipelineRunNode) -> list[dict]:
    assets = run_node.output_assets or []
    return list(assets[0]["rows"]) if assets else []


def test_a_run_with_no_actor_refuses_to_export(db_session: Session, project: Project) -> None:
    """A run without an actor has no principal row-level security can evaluate.

    Reading on the worker's privileged connection would publish every record to
    a downloadable file, so the node fails visibly instead of exporting.
    """
    _entity(db_session, project, entity_type="organization", name="Anyone")

    with pytest.raises(ManagedPipelineValidationError, match="needs a run actor"):
        _dispatch_query_as(db_session, project, {"limit": 50}, None)
