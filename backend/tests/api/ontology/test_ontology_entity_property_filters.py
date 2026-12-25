"""API coverage for typed property filters on the entities list + graph windows."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.network.projections import (
    load_projected_graph_window,
    materialize_network_graph_projection,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.property_filters import parse_property_filters
from backend.modules.ontology.property_values.service import (
    property_definitions_for_project,
    sync_entity_property_values,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed_definitions(db_session: Session, project: Project) -> None:
    for name, value_type in (
        ("state", "string"),
        ("enrollment", "number"),
        ("founded", "date"),
        ("accredited", "boolean"),
    ):
        db_session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                value_type=value_type,
            )
        )
    db_session.commit()


def _add_entity(
    db_session: Session,
    project: Project,
    *,
    name: str,
    entity_type: str = "school",
    mention_count: int = 1,
    properties: dict[str, Any] | None = None,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        mention_count=mention_count,
        properties=properties or {},
    )
    db_session.add(entity)
    db_session.commit()
    definitions = property_definitions_for_project(
        db_session, tenant_id=entity.tenant_id, project_id=project.id
    )
    sync_entity_property_values(db_session, entity, definitions_by_name=definitions)
    db_session.commit()
    return entity


def _seed_schools(db_session: Session, project: Project) -> tuple[Entity, Entity, Entity]:
    _seed_definitions(db_session, project)
    wisconsin = _add_entity(
        db_session,
        project,
        name="Blessed Sacrament School",
        mention_count=3,
        properties={
            "state": "WI",
            "enrollment": "1,200 students",
            "founded": "1885",
        },
    )
    illinois = _add_entity(
        db_session,
        project,
        name="St. Ignatius Academy",
        mention_count=2,
        properties={
            "state": "IL",
            "enrollment": "300",
            "founded": "1920-05-01",
        },
    )
    office = _add_entity(
        db_session,
        project,
        name="Parish Office",
        entity_type="organization",
        mention_count=1,
        properties={},
    )
    return wisconsin, illinois, office


def _listed_names(client: TestClient, project: Project, prop: list[str]) -> set[str]:
    params: list[tuple[str, str]] = [("project_id", str(project.id))]
    params.extend(("prop", item) for item in prop)
    response = client.get("/api/ontology/entities", params=params)
    assert response.status_code == 200, response.text
    return {row["canonical_name"] for row in response.json()}


def test_entities_list_filters_by_string_eq(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_schools(db_session, project)

    assert _listed_names(admin_client, project, ["state:eq:WI"]) == {"Blessed Sacrament School"}


def test_entities_list_filters_by_in_membership(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_schools(db_session, project)

    assert _listed_names(admin_client, project, ["state:in:WI,IL"]) == {
        "Blessed Sacrament School",
        "St. Ignatius Academy",
    }


def test_entities_list_filters_numeric_between_over_dirty_values(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_schools(db_session, project)

    # "1,200 students" parsed into value_number=1200 by the sidecar sync.
    assert _listed_names(admin_client, project, ["enrollment:between:1000:2000"]) == {
        "Blessed Sacrament School"
    }
    assert _listed_names(admin_client, project, ["enrollment:lte:500"]) == {"St. Ignatius Academy"}


def test_entities_list_filters_by_contains(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_schools(db_session, project)

    assert _listed_names(admin_client, project, ["state:contains:w"]) == {
        "Blessed Sacrament School"
    }


def test_entities_list_filters_by_date_bound(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_schools(db_session, project)

    assert _listed_names(admin_client, project, ["founded:gte:1900-01-01"]) == {
        "St. Ignatius Academy"
    }


def test_entities_list_ands_multiple_filters_and_composes_with_entity_type(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_schools(db_session, project)

    assert _listed_names(
        admin_client,
        project,
        ["state:in:WI,IL", "enrollment:gt:1000"],
    ) == {"Blessed Sacrament School"}
    response = admin_client.get(
        "/api/ontology/entities",
        params=[
            ("project_id", str(project.id)),
            ("entity_type", "organization"),
            ("prop", "state:exists"),
        ],
    )
    assert response.status_code == 200, response.text
    assert response.json() == []


def test_entities_list_rejects_malformed_filters(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_schools(db_session, project)

    bad_op = admin_client.get(
        "/api/ontology/entities",
        params=[("project_id", str(project.id)), ("prop", "state:sideways:WI")],
    )
    bad_number = admin_client.get(
        "/api/ontology/entities",
        params=[("project_id", str(project.id)), ("prop", "enrollment:gt:abc")],
    )
    bad_date = admin_client.get(
        "/api/ontology/entities",
        params=[("project_id", str(project.id)), ("prop", "founded:lt:soon")],
    )
    too_many = admin_client.get(
        "/api/ontology/entities",
        params=[("project_id", str(project.id))] + [("prop", "state:eq:WI")] * 33,
    )

    assert bad_op.status_code == 422
    assert bad_number.status_code == 422
    assert bad_date.status_code == 422
    assert too_many.status_code == 422


def test_entities_list_boolean_facet_values_round_trip(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_schools(db_session, project)
    _add_entity(
        db_session,
        project,
        name="Charter Academy",
        properties={"accredited": "Y"},
    )

    # Multi facets serve boolean rows' raw value_text ("Y"), so the exact
    # facet value must round-trip through a membership filter without a 422.
    assert _listed_names(admin_client, project, ["accredited:in:Y"]) == {"Charter Academy"}
    # eq-style ops parse with the writer's word set: Y means true.
    assert _listed_names(admin_client, project, ["accredited:eq:Y"]) == {"Charter Academy"}


def test_entities_list_property_filters_stay_project_and_tenant_scoped(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_schools(db_session, project)
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other Project",
        owner_id=project.owner_id,
    )
    db_session.add(other)
    db_session.commit()
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=other.tenant_id,
            project_id=other.id,
            name="state",
            value_type="string",
        )
    )
    db_session.commit()
    _add_entity(
        db_session,
        other,
        name="Other Project School",
        properties={"state": "WI"},
    )
    # Legacy pre-tenant-stamping state: a NULL-tenant entity whose typed rows
    # sync against the project's NULL-tenant definitions, so the rows are
    # stamped tenant NULL too (rows always carry the ENTITY's tenant).
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=None,
            project_id=project.id,
            name="state",
            value_type="string",
        )
    )
    db_session.commit()
    legacy = Entity(
        tenant_id=None,
        project_id=project.id,
        entity_type="school",
        canonical_name="Legacy Tenantless School",
        mention_count=1,
        properties={"state": "WI"},
    )
    db_session.add(legacy)
    db_session.commit()
    legacy_definitions = property_definitions_for_project(
        db_session, tenant_id=None, project_id=project.id
    )
    sync_entity_property_values(db_session, legacy, definitions_by_name=legacy_definitions)
    db_session.commit()

    # While the entity itself is NULL-tenant it stays invisible to the
    # tenanted project scope (typed rows and all), and the other project's
    # rows never leak.
    assert _listed_names(admin_client, project, ["state:eq:WI"]) == {"Blessed Sacrament School"}

    # Tenant backfill shape (migrations 0341/0342): the entity gains the
    # project's tenant while its typed rows keep the legacy NULL stamp. The
    # match-or-NULL tenant predicate must keep those rows filterable.
    legacy.tenant_id = project.tenant_id
    db_session.add(legacy)
    db_session.commit()

    assert _listed_names(admin_client, project, ["state:eq:WI"]) == {
        "Blessed Sacrament School",
        "Legacy Tenantless School",
    }


def test_projected_graph_window_applies_property_filters(
    db_session: Session,
    project: Project,
) -> None:
    wisconsin, illinois, _office = _seed_schools(db_session, project)
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=wisconsin.id,
            to_entity_id=illinois.id,
            relationship_type="rival_of",
            properties={},
        )
    )
    db_session.commit()
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    window = load_projected_graph_window(
        db_session,
        projection=projection,
        max_nodes=50,
        max_edges=50,
        property_filters=parse_property_filters(["state:eq:WI"]),
    )

    assert [node["label"] for node in window.nodes] == [
        "Blessed Sacrament School",
        "St. Ignatius Academy",
    ]
    assert len(window.edges) == 1
    unfiltered = load_projected_graph_window(
        db_session,
        projection=projection,
        max_nodes=50,
        max_edges=50,
    )
    assert len(unfiltered.nodes) == 3


def test_facets_string_entries_carry_total_counts(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """String facet entries report how many rows carry the property.

    top_values is truncated to ten, so its sum understates coverage for any
    wider vocabulary; the entry-level count matches what number/date entries
    already carry and is what coverage surfaces render.
    """

    _seed_schools(db_session, project)

    # Push the vocabulary past the ten-value truncation so the assertion
    # can tell a real total from a sum over the truncated list.
    for index in range(12):
        _add_entity(
            db_session,
            project,
            name=f"Academy {index}",
            properties={"state": f"S{index:02d}"},
        )

    response = admin_client.get(
        "/api/ontology/entities/facets", params={"project_id": str(project.id)}
    )
    assert response.status_code == 200, response.text
    by_key = {row["key"]: row for row in response.json()["filterable_properties"]}
    state = by_key["state"]
    assert len(state["top_values"]) == 10
    assert state["count"] == 14
    assert state["count"] > sum(v["count"] for v in state["top_values"])


def test_facets_entity_types_carry_the_newest_claimed_instant(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """A type facet says how fresh a layer is: the newest ``valid_from`` an
    entity of the type claims, falling back to when a sync last touched it.
    A feed that stopped is otherwise indistinguishable from a quiet world."""

    from datetime import datetime, timezone

    _seed_schools(db_session, project)
    dated = _add_entity(db_session, project, name="Dated Academy")
    dated.valid_from = datetime(2030, 1, 2, 3, 4, tzinfo=timezone.utc)
    db_session.add(dated)
    db_session.commit()

    response = admin_client.get(
        "/api/ontology/entities/facets", params={"project_id": str(project.id)}
    )
    assert response.status_code == 200, response.text
    [row] = [r for r in response.json()["entity_types"] if r["name"] == "school"]
    assert row["count"] >= 3
    # The one claimed instant in the future outranks every sync timestamp.
    assert datetime.fromisoformat(row["latest_at"]) == datetime(
        2030, 1, 2, 3, 4, tzinfo=timezone.utc
    )

    dated.valid_from = None
    db_session.add(dated)
    db_session.commit()
    response = admin_client.get(
        "/api/ontology/entities/facets", params={"project_id": str(project.id)}
    )
    [row] = [r for r in response.json()["entity_types"] if r["name"] == "school"]
    # With no bound instant the type is as fresh as its newest sync.
    assert datetime.fromisoformat(row["latest_at"]) <= datetime.now(timezone.utc)
    assert datetime.fromisoformat(row["latest_at"]).year >= 2026


def test_facet_schema_skips_observed_value_aggregates(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Workspace filter chrome must not aggregate every observed value."""

    import backend.api.ontology.entity_facets as facet_builder

    _seed_schools(db_session, project)

    def fail_if_aggregated(*_args, **_kwargs) -> None:
        raise AssertionError("lightweight facet schema scanned observed values")

    monkeypatch.setattr(facet_builder, "project_property_facets", fail_if_aggregated)
    response = admin_client.get(
        "/api/ontology/entities/facets",
        params={
            "project_id": str(project.id),
            "include_property_stats": "false",
        },
    )

    assert response.status_code == 200, response.text
    by_key = {row["key"]: row for row in response.json()["filterable_properties"]}
    assert by_key == {
        "accredited": {"key": "accredited", "value_type": "boolean"},
        "enrollment": {"key": "enrollment", "value_type": "number"},
        "founded": {"key": "founded", "value_type": "date"},
        "state": {"key": "state", "value_type": "string"},
    }


def test_facets_can_aggregate_one_selected_property(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.api.ontology.entity_facets as facet_builder

    _seed_schools(db_session, project)

    def fail_if_type_counts_run(*_args, **_kwargs) -> None:
        raise AssertionError("property detail recomputed entity type counts")

    monkeypatch.setattr(facet_builder, "active_entity_aggregates_by_type", fail_if_type_counts_run)

    response = admin_client.get(
        "/api/ontology/entities/facets",
        params={
            "project_id": str(project.id),
            "property_key": "state",
            "include_entity_types": "false",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["entity_types"] == []
    properties = response.json()["filterable_properties"]
    assert [row["key"] for row in properties] == ["state"]
    assert {row["value"] for row in properties[0]["top_values"]} == {"WI", "IL"}


def test_facet_schema_does_not_reveal_properties_carried_only_by_restricted_records(
    db_session: Session,
    project: Project,
    normal_user,
) -> None:
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.ontology.property_values.facets import (
        project_property_facet_schema,
    )
    from backend.modules.permissions import add_member
    from backend.tests.support.guest_access import (
        define_dimension,
        grant_principal,
        restrict_entity,
    )

    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed_schools(db_session, project)
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="salary",
            value_type="number",
        )
    )
    db_session.commit()
    restricted = _add_entity(
        db_session,
        project,
        name="Restricted Employee",
        properties={"salary": "100000"},
    )
    defined = define_dimension(db_session, project, "payroll", ["staff"])
    restrict_entity(db_session, defined, restricted.id, "staff")
    reader = AccessPrincipal("user", str(normal_user.id))

    def keys() -> set[str]:
        with tenant_scope(project.tenant_id), principal_scope(reader):
            schema = project_property_facet_schema(db_session, project.id)
        return {row["key"] for row in schema["filterable_properties"]}

    assert "state" in keys()
    assert "salary" not in keys()

    grant_principal(db_session, defined, reader, "staff")
    assert "salary" in keys()


def test_facet_counts_fold_through_the_active_graph_revision(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """A merge-retired entity's sidecar rows must not inflate facet counts.

    Every list surface folds retired members through the active revision;
    aggregates counting their rows anyway made coverage numerators disagree
    with the totals readers can actually see (observed as 478 phantom
    athletes across every coverage bar).
    """

    import uuid as uuid_module

    from backend.models.knowledge.identity_resolution import (
        GRAPH_REVISION_ACTIVE,
        EntityGraphRevision,
        EntityGraphRevisionMembership,
    )

    wisconsin, illinois, _office = _seed_schools(db_session, project)

    response = admin_client.get(
        "/api/ontology/entities/facets", params={"project_id": str(project.id)}
    )
    assert response.status_code == 200, response.text
    by_key = {row["key"]: row for row in response.json()["filterable_properties"]}
    assert by_key["state"]["count"] == 2

    revision = EntityGraphRevision(
        id=uuid_module.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
    )
    db_session.add(revision)
    db_session.add(
        EntityGraphRevisionMembership(
            id=uuid_module.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=wisconsin.id,
            member_entity_id=illinois.id,
            membership_status="merged",
        )
    )
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    response = admin_client.get(
        "/api/ontology/entities/facets", params={"project_id": str(project.id)}
    )
    assert response.status_code == 200, response.text
    by_key = {row["key"]: row for row in response.json()["filterable_properties"]}
    state = by_key["state"]
    assert state["count"] == 1
    assert {v["value"] for v in state["top_values"]} == {"WI"}


def test_facets_top_values_limit_widens_the_vocabulary(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_schools(db_session, project)
    for index in range(15):
        _add_entity(
            db_session,
            project,
            name=f"Prep {index}",
            properties={"state": f"T{index:02d}"},
        )

    default = admin_client.get(
        "/api/ontology/entities/facets", params={"project_id": str(project.id)}
    )
    widened = admin_client.get(
        "/api/ontology/entities/facets",
        params={"project_id": str(project.id), "top_values_limit": 50},
    )
    assert default.status_code == 200 and widened.status_code == 200

    def by_key(response):
        return {row["key"]: row for row in response.json()["filterable_properties"]}

    assert len(by_key(default)["state"]["top_values"]) == 10
    assert len(by_key(widened)["state"]["top_values"]) == 17
