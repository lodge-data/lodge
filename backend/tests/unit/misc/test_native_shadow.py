"""A native time-series property behaves like any other property once written."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, delete, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_types.crud import create_type_definition
from backend.modules.ontology.timeseries.native_geo_series import latest_observation_rows
from backend.modules.ontology.timeseries.native_shadow import (
    SHADOW_MARKER,
    apply_native_shadows,
)
from backend.modules.ontology.timeseries.observations import (
    insert_entity_timeseries_observation,
)
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.property_values import (
    readable_values,
    set_rule_properties,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.guest_access import define_dimension, grant_principal, owner_role

pytestmark = pytest.mark.unit
UTC = timezone.utc


def _person(session: Session, project: Project, **properties: object) -> Entity:
    # The sidecar is typed by declaration; an undeclared property has no row.
    session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="professional_title",
            value_type="string",
        )
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada Example",
        properties=dict(properties),
    )
    session.add(entity)
    session.flush()
    return entity


def _observe(
    session: Session,
    entity: Entity,
    name: str,
    value: object,
    *,
    valid_from: datetime | None,
    observed_at: datetime = datetime(2026, 9, 1, tzinfo=UTC),
) -> None:
    insert_entity_timeseries_observation(
        session,
        entity=entity,
        property_name=name,
        observed_at=observed_at,
        valid_from=valid_from,
        value=value,
        value_type="number" if isinstance(value, (int, float)) else "string",
        evidence="Recorded by the test.",
        actor_id=None,
    )
    session.flush()


def test_the_latest_value_becomes_the_shadow_and_reaches_the_sidecar(
    db_session: Session, project: Project
) -> None:
    ada = _person(db_session, project)
    _observe(
        db_session,
        ada,
        "professional_title",
        "Analyst",
        valid_from=datetime(2020, 1, 1, tzinfo=UTC),
    )
    _observe(
        db_session,
        ada,
        "professional_title",
        "Director",
        valid_from=datetime(2024, 1, 1, tzinfo=UTC),
    )
    _observe(
        db_session, ada, "professional_title", "CEO", valid_from=datetime(2099, 1, 1, tzinfo=UTC)
    )

    latest = latest_observation_rows(
        db_session,
        entity_ids=[ada.id],
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=["professional_title"],
        as_of=datetime(2026, 9, 2, tzinfo=UTC),
        per_property=True,
    )
    assert [row.value for row in latest] == ["Director"]

    assert apply_native_shadows(db_session, [ada], property_names=["professional_title"]) == 1
    assert ada.properties["professional_title"] == "Director"
    assert ada.properties[SHADOW_MARKER] == ["professional_title"]
    sidecar = db_session.scalars(
        select(OntologyPropertyValue)
        .where(col(OntologyPropertyValue.entity_id) == ada.id)
        .where(col(OntologyPropertyValue.property_name) == "professional_title")
    ).all()
    assert [row.value_text for row in sidecar] == ["Director"]
    # Unchanged history is not re-synced.
    assert apply_native_shadows(db_session, [ada], property_names=["professional_title"]) == 0


def test_a_property_with_no_history_is_left_alone(db_session: Session, project: Project) -> None:
    ada = _person(db_session, project, occupation="Rower")
    assert apply_native_shadows(db_session, [ada], property_names=["occupation"]) == 0
    assert ada.properties == {"occupation": "Rower"}


def test_coordinates_are_never_shadowed_one_axis_at_a_time(
    db_session: Session, project: Project
) -> None:
    # Placement pairs latitude and longitude by lineage; a shadow per axis
    # would join two observations into a place neither asserted.
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person",
        display_name="Person",
        properties=[
            {"name": "location_latitude", "type": "number", "temporal": False},
            {"name": "location_longitude", "type": "number", "temporal": False},
        ],
        geo_track_binding={
            "kind": "lat_lon_series",
            "lat_property": "location_latitude",
            "lon_property": "location_longitude",
        },
    )
    ada = _person(db_session, project)
    _observe(
        db_session, ada, "location_latitude", 43.07, valid_from=datetime(2024, 1, 1, tzinfo=UTC)
    )
    assert (
        apply_native_shadows(
            db_session, [ada], property_names=["location_latitude", "location_longitude"]
        )
        == 0
    )
    assert "location_latitude" not in (ada.properties or {})


def test_a_shadow_whose_history_is_gone_is_removed(db_session: Session, project: Project) -> None:
    ada = _person(db_session, project, occupation="Rower")
    _observe(
        db_session,
        ada,
        "professional_title",
        "Analyst",
        valid_from=datetime(2020, 1, 1, tzinfo=UTC),
    )
    apply_native_shadows(db_session, [ada], property_names=["professional_title"])
    db_session.execute(
        delete(EntityTimeSeriesObservation).where(
            col(EntityTimeSeriesObservation.entity_id) == ada.id
        )
    )
    assert apply_native_shadows(db_session, [ada], property_names=["professional_title"]) == 1
    assert ada.properties == {"occupation": "Rower"}


def _user(db_session: Session, email: str) -> User:
    user = User(email=email, display_name=email[0], hashed_password="x", is_active=True)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def test_a_protected_property_shadow_stays_protected(db_session: Session, project: Project) -> None:
    # The property bag feeds aggregates and vocabularies; a protected value must
    # reach it only through the policed protected-value store.
    ada = _person(db_session, project, professional_title="Analyst")
    _observe(
        db_session,
        ada,
        "professional_title",
        "Director",
        valid_from=datetime(2024, 1, 1, tzinfo=UTC),
    )
    defined = define_dimension(db_session, project, "team", ["staff"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["staff"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            ada.id,
            uuid.uuid4(),
            {"professional_title": requirement},
        )

    @contextmanager
    def system_session() -> Iterator[Session]:
        with owner_role(db_session):
            yield db_session

    drain(system_session)  # type: ignore[arg-type]
    entity_id = ada.id
    with owner_role(db_session):
        assert apply_native_shadows(db_session, [ada], property_names=["professional_title"]) == 1
        db_session.flush()
    db_session.expire_all()

    reader = User(tenant_id=project.tenant_id, email="reader@example.com", display_name="Reader")
    db_session.add(reader)
    db_session.flush()
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=reader.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=project.tenant_id),
            added_by=project.owner_id,
        )
    )
    db_session.flush()
    principal = AccessPrincipal("user", str(reader.id))

    def visible_title() -> object:
        with tenant_scope(project.tenant_id), principal_scope(principal):
            stored = db_session.execute(
                text("SELECT properties::jsonb->'professional_title' FROM entities WHERE id=:id"),
                {"id": entity_id},
            ).scalar_one()
            protected = readable_values(db_session, AssetKind.ENTITY, [entity_id])
        return protected.get(entity_id, {}).get("professional_title", stored)

    assert visible_title() is None
    grant_principal(db_session, defined, principal, "staff")
    assert visible_title() == "Director"


def test_values_that_hold_at_once_all_become_the_shadow(
    db_session: Session, project: Project
) -> None:
    # Two governed rows at one instant are two assertions (an athlete who is
    # also a student); the shadow keeps both rather than one at random.
    ada = _person(db_session, project)
    started = datetime(2024, 1, 1, tzinfo=UTC)
    _observe(db_session, ada, "professional_title", "Student", valid_from=started)
    _observe(db_session, ada, "professional_title", "Athlete", valid_from=started)
    _observe(db_session, ada, "professional_title", "Athlete", valid_from=started)

    assert apply_native_shadows(db_session, [ada], property_names=["professional_title"]) == 1
    assert ada.properties["professional_title"] == ["Athlete", "Student"]
    sidecar = db_session.scalars(
        select(OntologyPropertyValue.value_text)
        .where(col(OntologyPropertyValue.entity_id) == ada.id)
        .where(col(OntologyPropertyValue.property_name) == "professional_title")
    ).all()
    assert sidecar == ["Athlete; Student"]


def test_a_later_report_of_the_same_instant_supersedes_the_earlier_one(
    db_session: Session, project: Project
) -> None:
    ada = _person(db_session, project)
    started = datetime(2024, 1, 1, tzinfo=UTC)
    _observe(
        db_session,
        ada,
        "professional_title",
        "Analyst",
        valid_from=started,
        observed_at=datetime(2026, 9, 1, tzinfo=UTC),
    )
    _observe(
        db_session,
        ada,
        "professional_title",
        "Director",
        valid_from=started,
        observed_at=datetime(2026, 9, 5, tzinfo=UTC),
    )

    apply_native_shadows(db_session, [ada], property_names=["professional_title"])
    assert ada.properties["professional_title"] == "Director"
