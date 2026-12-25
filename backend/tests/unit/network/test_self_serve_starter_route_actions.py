"""The operations starter's route actions write their route plans as json values.

"Reroute via El Paso" and "Restore original route" copy a route plan object
between the starter's route properties. Those properties are declared ``json``,
so the type-checked effect writes accept the objects and the values round-trip.
A project installed before the ``json`` type existed declares them ``string``;
revision 0921 redeclares them, after which the same actions succeed.
"""

from __future__ import annotations

import copy
import importlib
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.tenants.self_serve_starter import (
    load_starter_definition,
    provision_operations_starter,
)
from backend.tests.support.self_serve_operation_assertions import assert_recovery_route_round_trip
from backend.tests.support.self_serve_signup import configure_operations_starter

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("native_scratch_for_small_tests")]

_ROUTE_PROPERTIES = {
    "shipment": {"planned_route"},
    "delivery_exception": {"planned_route", "baseline_route", "recovery_route"},
}
_MIGRATION = importlib.import_module("backend.migrations.versions.0921_json_mapped_properties")


@pytest.fixture
def starter_settings(monkeypatch: pytest.MonkeyPatch, session_factory) -> None:
    configure_operations_starter(monkeypatch, session_factory)


def test_starter_reroute_and_restore_round_trip_route_plans(
    db_session: Session, project: Project, admin_user: User, starter_settings: None
) -> None:
    provision_operations_starter(db_session, project=project, actor_id=admin_user.id)

    assert _declared_route_types(db_session, project) == _routes_declared("json")
    _assert_round_trip(db_session, project, admin_user)


def test_migration_redeclares_routes_of_a_starter_installed_as_string(
    db_session: Session, project: Project, admin_user: User, starter_settings: None
) -> None:
    provision_operations_starter(
        db_session,
        project=project,
        actor_id=admin_user.id,
        definition=_legacy_starter_definition(),
    )
    assert _declared_route_types(db_session, project) == _routes_declared("string")
    untouched = _non_route_properties(db_session, project)

    db_session.execute(text(_MIGRATION.UPGRADE_SQL))
    db_session.flush()
    db_session.expire_all()

    assert _declared_route_types(db_session, project) == _routes_declared("json")
    # Only the json-mapped string properties change; order and every other
    # declaration stay as they were.
    assert _non_route_properties(db_session, project) == untouched
    _assert_round_trip(db_session, project, admin_user)


def test_migration_downgrade_returns_json_properties_to_string(
    db_session: Session, project: Project, admin_user: User, starter_settings: None
) -> None:
    provision_operations_starter(db_session, project=project, actor_id=admin_user.id)

    db_session.execute(text(_MIGRATION.DOWNGRADE_SQL))
    db_session.flush()
    db_session.expire_all()

    assert _declared_route_types(db_session, project) == _routes_declared("string")


def _assert_round_trip(db_session: Session, project: Project, actor: User) -> None:
    entities = list(db_session.exec(select(Entity).where(Entity.project_id == project.id)).all())
    exception = next(e for e in entities if e.properties.get("exception_id") == "EXC-1042")
    shipment = next(e for e in entities if e.properties.get("shipment_id") == "SHP-1042")
    operations = list(
        db_session.exec(
            select(OntologyOperationTypeDefinition).where(
                OntologyOperationTypeDefinition.project_id == project.id
            )
        ).all()
    )
    baseline = copy.deepcopy(exception.properties["baseline_route"])
    recovery = copy.deepcopy(exception.properties["recovery_route"])

    assert_recovery_route_round_trip(
        db_session,
        exception=exception,
        shipment=shipment,
        operations=operations,
        actor=actor,
    )

    # The helper ends rerouted: the plan is the recovery object, unchanged,
    # and the source objects the actions copy from were never rewritten.
    assert exception.properties["planned_route"] == recovery
    assert exception.properties["recovery_route"] == recovery
    assert exception.properties["baseline_route"] == baseline


def _routes_declared(property_type: str) -> dict[str, dict[str, str]]:
    return {
        entity_type: {name: property_type for name in names}
        for entity_type, names in _ROUTE_PROPERTIES.items()
    }


def _legacy_starter_definition() -> dict[str, Any]:
    definition = load_starter_definition()
    for entity_type in definition["entity_types"]:
        for prop in entity_type["properties"]:
            if prop["name"] in _ROUTE_PROPERTIES.get(entity_type["name"], set()):
                prop["type"] = "string"
    return definition


def _type_rows(db_session: Session, project: Project) -> list[EntityTypeDefinition]:
    return list(
        db_session.exec(
            select(EntityTypeDefinition).where(EntityTypeDefinition.project_id == project.id)
        ).all()
    )


def _declared_route_types(db_session: Session, project: Project) -> dict[str, dict[str, str]]:
    return {
        row.name: {
            prop["name"]: prop["type"]
            for prop in row.properties
            if prop["name"] in _ROUTE_PROPERTIES[row.name]
        }
        for row in _type_rows(db_session, project)
        if row.name in _ROUTE_PROPERTIES
    }


def _non_route_properties(db_session: Session, project: Project) -> dict[str, list[Any]]:
    return {
        row.name: [
            prop
            for prop in row.properties
            if prop["name"] not in _ROUTE_PROPERTIES.get(row.name, set())
        ]
        for row in _type_rows(db_session, project)
    }
