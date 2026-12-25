"""Branch write cases for ontology entities, relationships, and observations."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, select

from backend.core.ontology.registry.relationships import create_relationship
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.tests.support.branch_main_writes import (
    BranchWriteCase,
    main_entity,
    main_row,
    projection_envelope,
)

_PERSON = {"given_name": "Elsa", "family_name": "Shelby"}


def _seed_person(session: Session, project: Project, _user: User) -> dict[str, Any]:
    return {
        "project": project,
        "entity": main_entity(session, project, name="Elsa Shelby", properties=_PERSON),
    }


def _profile_request(context: dict[str, Any], attempt: int):
    name = "Shaffer" if attempt == 1 else "Schaffer"
    return (
        "PATCH",
        f"/api/ontology/entities/{context['entity'].id}/profile",
        {"properties": {"family_name": name}},
    )


def _person_unchanged(session: Session, context: dict[str, Any]) -> None:
    assert main_row(session, Entity, context["entity"].id).properties == _PERSON


def _seed_edge(session: Session, project: Project, _user: User) -> dict[str, Any]:
    left = main_entity(session, project, name="Ada Left")
    right = main_entity(session, project, name="Bo Right")
    edge = create_relationship(
        session,
        project.id,
        left.id,
        right.id,
        "knows",
        projection_envelope=projection_envelope(session, project),
        valid_from=datetime(2020, 1, 1, tzinfo=timezone.utc),
    )
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    session.add(EntityTypeDefinition(**scoped, name="person", display_name="Person"))
    for name in ("knows", "works_with", "mentors"):
        session.add(
            RelationshipTypeDefinition(
                **scoped,
                name=name,
                display_name=name.replace("_", " ").title(),
                from_entity_type="person",
                to_entity_type="person",
                cardinality="many_to_many",
            )
        )
    session.commit()
    session.refresh(edge)
    return {"project": project, "left": left, "right": right, "edge": edge}


def _interval_request(context: dict[str, Any], attempt: int):
    year = "2021" if attempt == 1 else "2022"
    return (
        "PATCH",
        f"/api/ontology/relationships/{context['edge'].id}/valid-interval",
        {"project_id": str(context["project"].id), "valid_from": f"{year}-01-01", "valid_to": None},
    )


def _edge_unchanged(session: Session, context: dict[str, Any]) -> None:
    edge = main_row(session, EntityRelationship, context["edge"].id)
    assert edge.valid_from == datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert edge.from_entity_id == context["left"].id
    assert edge.to_entity_id == context["right"].id


def _create_edge_request(context: dict[str, Any], attempt: int):
    return (
        "POST",
        "/api/ontology/relationships",
        {
            "project_id": str(context["project"].id),
            "from_entity_id": str(context["left"].id),
            "to_entity_id": str(context["right"].id),
            "relationship_type": "works_with" if attempt == 1 else "mentors",
        },
    )


def _endpoints_unchanged(session: Session, context: dict[str, Any]) -> None:
    _edge_unchanged(session, context)
    main_edges = session.exec(
        select(EntityRelationship)
        .where(EntityRelationship.project_id == context["project"].id)
        .where(EntityRelationship.project_branch_id.is_(None))  # type: ignore[union-attr]
        .execution_options(include_all_project_branches=True)
    ).all()
    assert {edge.relationship_type for edge in main_edges} == {"knows"}


def _observation_request(context: dict[str, Any], attempt: int):
    return (
        "POST",
        f"/api/ontology/entities/{context['entity'].id}/timeseries/location/observations",
        {
            "project_id": str(context["project"].id),
            "observations": [
                {
                    "observed_at": f"2026-0{attempt}-01T12:00:00Z",
                    "value": "Austin" if attempt == 1 else "Dallas",
                    "value_type": "string",
                    "evidence": "Profile states this residence.",
                }
            ],
        },
    )


def _no_main_observations(session: Session, context: dict[str, Any]) -> None:
    _person_unchanged(session, context)
    main_observations = session.exec(
        select(EntityTimeSeriesObservation)
        .where(EntityTimeSeriesObservation.entity_id == context["entity"].id)
        .execution_options(include_all_project_branches=True)
    ).all()
    assert [row for row in main_observations if row.project_branch_id is None] == []


def _seed_temporal_person(session: Session, project: Project, user: User) -> dict[str, Any]:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="person",
            display_name="Person",
            properties=[
                {"name": "given_name", "type": "string"},
                {"name": "family_name", "type": "string"},
                {"name": "location", "type": "string", "temporal": True},
            ],
        )
    )
    session.commit()
    return _seed_person(session, project, user)


def _dated_location(attempt: int) -> dict[str, Any]:
    return {
        "location": {
            "value": "Austin" if attempt == 1 else "Dallas",
            "valid_from": f"202{attempt}-01-01",
        }
    }


def _dated_profile_request(context: dict[str, Any], attempt: int):
    return (
        "PATCH",
        f"/api/ontology/entities/{context['entity'].id}/profile",
        {"properties": _dated_location(attempt)},
    )


def _dated_bulk_request(context: dict[str, Any], attempt: int):
    return (
        "POST",
        "/api/ontology/entities/profiles/batch",
        {
            "items": [
                {"entity_id": str(context["entity"].id), "properties": _dated_location(attempt)}
            ]
        },
    )


def _dated_on_branch_only(session: Session, context: dict[str, Any]) -> None:
    """Main is untouched and both dated values landed on the one branch fork."""

    _no_main_observations(session, context)
    rows = session.exec(
        select(EntityTimeSeriesObservation)
        .where(EntityTimeSeriesObservation.property_name == "location")
        .where(EntityTimeSeriesObservation.project_branch_id == context["branch_id"])
        .execution_options(include_all_project_branches=True)
    ).all()
    assert sorted(row.value for row in rows) == ["Austin", "Dallas"]
    assert len({row.entity_id for row in rows}) == 1
    assert rows[0].entity_id != context["entity"].id


def _bulk_item_applied(session: Session, context: dict[str, Any]) -> None:
    for attempt in (1, 2):
        [result] = context[f"response_{attempt}"]["results"]
        assert result["ok"] is True, result
    _dated_on_branch_only(session, context)


def _seed_typed_person(session: Session, project: Project, user: User) -> dict[str, Any]:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="person",
            display_name="Person",
            properties=[
                {"name": "given_name", "type": "string"},
                {"name": "family_name", "type": "string"},
                {"name": "age", "type": "number", "integer": True},
            ],
        )
    )
    session.commit()
    return _seed_person(session, project, user)


def _typed_profile_request(context: dict[str, Any], attempt: int):
    # The second write replaces the first one's value, so it says it corrects it.
    corrects = {"corrects": ["age"]} if attempt == 2 else {}
    return (
        "PATCH",
        f"/api/ontology/entities/{context['entity'].id}/profile",
        {"properties": {"age": str(40 + attempt)}, **corrects},
    )


def _typed_on_branch_only(session: Session, context: dict[str, Any]) -> None:
    """Main keeps its properties; the fork holds the coerced number."""

    _person_unchanged(session, context)
    assert context["response_1"]["properties"]["age"] == 41
    assert context["response_2"]["properties"]["age"] == 42


ONTOLOGY_CASES: list[BranchWriteCase] = [
    BranchWriteCase(
        route="PATCH /api/ontology/entities/{entity_id}/profile",
        seed=_seed_person,
        request=_profile_request,
        verify_main=_person_unchanged,
    ),
    BranchWriteCase(
        route="PATCH /api/ontology/relationships/{relationship_id}/valid-interval",
        seed=_seed_edge,
        request=_interval_request,
        verify_main=_edge_unchanged,
    ),
    BranchWriteCase(
        route="POST /api/ontology/relationships",
        seed=_seed_edge,
        request=_create_edge_request,
        verify_main=_endpoints_unchanged,
    ),
    BranchWriteCase(
        route="POST /api/ontology/entities/{entity_id}/timeseries/{property_name}/observations",
        seed=_seed_person,
        request=_observation_request,
        verify_main=_no_main_observations,
    ),
    BranchWriteCase(
        route="PATCH /api/ontology/entities/{entity_id}/profile (dated temporal value)",
        seed=_seed_temporal_person,
        request=_dated_profile_request,
        verify_main=_dated_on_branch_only,
    ),
    BranchWriteCase(
        route="POST /api/ontology/entities/profiles/batch (dated temporal value)",
        seed=_seed_temporal_person,
        request=_dated_bulk_request,
        verify_main=_bulk_item_applied,
    ),
    BranchWriteCase(
        route="PATCH /api/ontology/entities/{entity_id}/profile (declared type coercion)",
        seed=_seed_typed_person,
        request=_typed_profile_request,
        verify_main=_typed_on_branch_only,
    ),
]
