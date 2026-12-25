"""Empty, undefined and hidden time-series properties on the timeline read.

A property defined for the entity's type with no history for this entity is an
empty series (200). An undefined property and an entity the caller cannot read
stay 404, and neither can be told apart from a missing entity by its response.
A property whose protected values the caller is not cleared for has no readable
history, so it answers exactly as a defined property with no history does.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.timeseries.definitions import defined_timeseries_property
from backend.modules.ontology.timeseries.observations import insert_entity_timeseries_observation
from backend.modules.ontology.timeseries.service import read_entity_timeseries
from backend.modules.ontology.timeseries.sql import TimeSeriesReadError
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.tabular.test_ontology_entity_timeseries import (
    _make_datatable,
    _make_entity_with_ref,
)
from backend.tests.conftest import _token_for
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

WINDOW = {"start": "2026-05-08T00:00:00Z", "end": "2026-05-08T23:59:59Z"}


def _entity(
    session: Session,
    project: Project,
    *,
    entity_type: str = "cryptocurrency",
    properties: dict | None = None,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=f"{entity_type} {uuid.uuid4().hex[:6]}",
        properties=properties or {},
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _observe(session: Session, entity: Entity, property_name: str, observed_at: datetime) -> None:
    insert_entity_timeseries_observation(
        session,
        entity=entity,
        property_name=property_name,
        observed_at=observed_at,
        value="Austin, Texas",
        value_type="string",
        evidence="fixture",
        actor_id=None,
    )
    session.commit()


def _read(client: TestClient, entity: Entity, property_name: str, **params: str):
    return client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/{property_name}",
        params={**WINDOW, **params},
    )


def _assert_empty(response, *, entity: Entity, source_kind: str, value_type: str) -> None:
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity_id"] == str(entity.id)
    assert body["points"] == []
    assert body["point_count"] == 0
    assert body["truncated"] is False
    assert body["source_kind"] == source_kind
    assert body["value_type"] == value_type
    assert body["datatable_id"] is None


@pytest.mark.parametrize("granularity", ["raw", "day"])
def test_mapping_defined_property_without_history_is_an_empty_series(
    admin_client: TestClient, db_session: Session, project: Project, granularity: str
) -> None:
    _make_entity_with_ref(db_session, project, _make_datatable(db_session, project))
    no_games = _entity(db_session, project)

    response = _read(admin_client, no_games, "price", granularity=granularity)

    _assert_empty(response, entity=no_games, source_kind="datatable", value_type="number")
    assert response.json()["granularity"] == granularity


@pytest.mark.parametrize("granularity", ["raw", "day"])
def test_direct_property_without_history_in_window_is_an_empty_series(
    admin_client: TestClient, db_session: Session, project: Project, granularity: str
) -> None:
    _observe(
        db_session,
        _entity(db_session, project, entity_type="person"),
        "location",
        datetime(2026, 5, 8, 12, tzinfo=timezone.utc),
    )
    never_observed = _entity(db_session, project, entity_type="person")
    observed_earlier = _entity(db_session, project, entity_type="person")
    _observe(db_session, observed_earlier, "location", datetime(2020, 1, 1, tzinfo=timezone.utc))

    for entity in (never_observed, observed_earlier):
        response = _read(admin_client, entity, "location", granularity=granularity)
        _assert_empty(response, entity=entity, source_kind="direct", value_type="string")


def test_undefined_property_is_not_found(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity, _ref = _make_entity_with_ref(db_session, project, _make_datatable(db_session, project))
    other_type = _entity(db_session, project, entity_type="person")
    _observe(db_session, other_type, "location", datetime(2026, 5, 8, tzinfo=timezone.utc))

    # Unknown everywhere, defined only for another entity type by a mapping,
    # and defined only for another entity type by direct observations.
    for target, name in ((entity, "nonexistent"), (other_type, "price"), (entity, "location")):
        response = _read(admin_client, target, name)
        assert response.status_code == 404, (target.entity_type, name, response.text)
        assert response.json() == {"detail": f"Time-series property {name!r} not found."}


@pytest.mark.parametrize("status", ["superseded", "retired"])
def test_inactive_mapping_does_not_define_the_property(
    admin_client: TestClient, db_session: Session, project: Project, status: str
) -> None:
    _entity_with_ref, ref = _make_entity_with_ref(
        db_session, project, _make_datatable(db_session, project)
    )
    mapping = db_session.get(TabularOntologyMapping, ref.mapping_id)
    assert mapping is not None
    mapping.status = status
    db_session.add(mapping)
    db_session.commit()

    response = _read(admin_client, _entity(db_session, project), "price")

    assert response.status_code == 404
    assert response.json() == {"detail": "Time-series property 'price' not found."}


def test_branch_mapping_defines_the_property_only_on_its_branch(
    db_session: Session, project: Project
) -> None:
    table = _make_datatable(db_session, project)
    no_games = _entity(db_session, project)
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Season")
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        db_session.add(
            TabularOntologyMapping(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                status="active",
                name="branch box scores",
                schema_fingerprint="fixture",
                mapping_config={
                    "entity_type": "cryptocurrency",
                    "aggregation": "time_series",
                    "time_series_properties": [
                        {
                            "property": "price",
                            "timestamp_column": "timestamp",
                            "value_column": "price",
                            "value_type": "number",
                        }
                    ],
                },
            )
        )
        db_session.commit()

    def read() -> int:
        return read_entity_timeseries(
            db_session,
            entity=no_games,
            property_name="price",
            tenant_id=project.tenant_id,
            start=datetime(2026, 5, 8, tzinfo=timezone.utc),
            end=datetime(2026, 5, 9, tzinfo=timezone.utc),
            limit=100,
        ).point_count

    with pytest.raises(TimeSeriesReadError) as main_read:
        read()
    assert main_read.value.kind == "not_found"
    with selected_branch_scope(branch.id):
        assert read() == 0
        definition = defined_timeseries_property(
            db_session, entity=no_games, property_name="price", tenant_id=project.tenant_id
        )
    assert definition is not None
    assert definition.source_kind == "datatable"


def _member(session: Session, project: Project) -> User:
    user = User(
        tenant_id=project.tenant_id,
        email=f"member-{uuid.uuid4().hex}@example.test",
        display_name="Member",
    )
    session.add(user)
    session.flush()
    add_member(
        session, project_id=project.id, user_id=user.id, role="viewer", added_by=project.owner_id
    )
    session.commit()
    return user


def _client_as(client: TestClient, user: User, project: Project) -> TestClient:
    client.headers.update(
        {"Authorization": f"Bearer {_token_for(user)}", "X-Tenant-Id": str(project.tenant_id)}
    )
    return client


def test_a_protected_property_answers_like_one_with_no_history(
    client: TestClient, db_session: Session, project: Project
) -> None:
    _make_entity_with_ref(db_session, project, _make_datatable(db_session, project))
    protected = _entity(db_session, project)
    _observe(db_session, protected, "price", datetime(2026, 5, 8, 12, tzinfo=timezone.utc))
    no_history = _entity(db_session, project)
    keys = define_dimension(db_session, project, "team", ["staff"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["staff"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            protected.id,
            uuid.uuid4(),
            {"price": requirement},
        )
    db_session.commit()
    member = _member(db_session, project)
    reader = _client_as(client, member, project)

    denied = reader.get(f"/api/ontology/entities/{protected.id}/timeseries/price", params=WINDOW)
    empty = reader.get(f"/api/ontology/entities/{no_history.id}/timeseries/price", params=WINDOW)

    assert denied.status_code == empty.status_code == 200
    assert denied.json()["points"] == empty.json()["points"] == []
    assert "Austin" not in denied.text

    grant_principal(db_session, keys, AccessPrincipal("user", str(member.id)), "staff")
    db_session.commit()
    granted = reader.get(f"/api/ontology/entities/{protected.id}/timeseries/price", params=WINDOW)
    assert granted.status_code == 200 and "Austin" in granted.text


def test_a_restricted_entity_does_not_leak_through_an_empty_series(
    client: TestClient, db_session: Session, project: Project
) -> None:
    _make_entity_with_ref(db_session, project, _make_datatable(db_session, project))
    restricted = _entity(db_session, project)
    keys = define_dimension(db_session, project, "team", ["staff"])
    restricted_id = restricted.id
    restrict_entity(db_session, keys, restricted_id, "staff")
    db_session.commit()
    reader = _client_as(client, _member(db_session, project), project)

    defined = reader.get(f"/api/ontology/entities/{restricted_id}/timeseries/price", params=WINDOW)
    undefined = reader.get(
        f"/api/ontology/entities/{restricted_id}/timeseries/nonexistent", params=WINDOW
    )
    missing = reader.get(f"/api/ontology/entities/{uuid.uuid4()}/timeseries/price", params=WINDOW)

    assert defined.status_code == undefined.status_code == missing.status_code == 404
    assert defined.json() == undefined.json() == missing.json() == {"detail": "Entity not found."}


def test_read_resolves_source_membership_once(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """Refs and both direct-observation lookups share one membership query."""
    _make_entity_with_ref(db_session, project, _make_datatable(db_session, project))
    no_games = _entity(db_session, project)
    # A tenant with direct observations takes the full direct-observation path.
    _observe(
        db_session,
        _entity(db_session, project, entity_type="person"),
        "location",
        datetime(2026, 5, 8, tzinfo=timezone.utc),
    )
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany) -> None:
        statements.append(statement)

    for granularity in ("raw", "day"):
        statements.clear()
        event.listen(Engine, "before_cursor_execute", record)
        try:
            response = _read(admin_client, no_games, "price", granularity=granularity)
        finally:
            event.remove(Engine, "before_cursor_execute", record)
        assert response.status_code == 200, response.text
        membership = [sql for sql in statements if "effective_revision_memberships" in sql]
        assert len(membership) == 1, granularity


def test_unknown_name_stops_at_the_project_property_index(
    db_session: Session, project: Project
) -> None:
    """A random name costs one index probe, never a scan of the project.

    Every person in the project has observations of another name, so a plan
    that reached them would show up as an entity read or a second statement.
    """
    for _ in range(20):
        _observe(
            db_session,
            _entity(db_session, project, entity_type="person"),
            "location",
            datetime(2026, 5, 8, tzinfo=timezone.utc),
        )
    target = _entity(db_session, project, entity_type="person")
    captured: list[tuple[str, object]] = []

    def record(conn, cursor, statement, parameters, context, executemany) -> None:
        if "entity_timeseries_observations" in statement:
            captured.append((statement, parameters))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        definition = defined_timeseries_property(
            db_session, entity=target, property_name="no_such_name", tenant_id=project.tenant_id
        )
    finally:
        event.remove(Engine, "before_cursor_execute", record)

    assert definition is None
    assert len(captured) == 1, [sql for sql, _ in captured]
    statement, parameters = captured[0]
    assert "entity_timeseries_observations.project_id" in statement
    assert "entity_timeseries_observations.property_name" in statement
    assert " entities" not in statement
    connection = db_session.connection()
    connection.exec_driver_sql("ANALYZE entity_timeseries_observations")
    # A 20-row table is cheaper to read whole; take that choice away so the
    # plan shows which index the statement can be served from.
    connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
    plan = "\n".join(
        row[0] for row in connection.exec_driver_sql(f"EXPLAIN {statement}", parameters)
    )
    assert "ix_entity_ts_observations_project_property" in plan, plan


def test_unprotected_series_stays_readable_beside_a_protected_property(
    client: TestClient, db_session: Session, project: Project
) -> None:
    _make_entity_with_ref(db_session, project, _make_datatable(db_session, project))
    entity = _entity(db_session, project)
    _observe(db_session, entity, "price", datetime(2026, 5, 8, 12, tzinfo=timezone.utc))
    keys = define_dimension(db_session, project, "other_field", ["staff"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["staff"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            entity.id,
            uuid.uuid4(),
            {"salary": requirement},
        )
    db_session.commit()
    member = _member(db_session, project)
    reader = _client_as(client, member, project)
    result = reader.get(f"/api/ontology/entities/{entity.id}/timeseries/price", params=WINDOW)
    assert result.status_code == 200
    assert "Austin" in result.text
