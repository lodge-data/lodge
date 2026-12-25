"""Item links never resolve, link to, or describe a record the run's principal cannot read."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.effect_shapes import related_item_links
from backend.modules.ontology.operations.effects_item_links import resolve_item_links
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_entity
from backend.tests.unit.operations.test_operation_item_links import _effect, _world

pytestmark = pytest.mark.integration


def _resolve(session: Session, project: Project, items: list[dict]):
    scope = SimpleNamespace(project_id=project.id, tenant_id=project.tenant_id)
    return resolve_item_links(
        session,
        operation_type=scope,  # type: ignore[arg-type]
        run=scope,  # type: ignore[arg-type]
        related_entity_type="stock_reservation",
        links=related_item_links(_effect()),
        items=items,
        parameter="reservations",
    )


def _forget(session: Session, world) -> None:
    """Drop cached rows so lookups go to the database under the caller's policies."""
    for entity in world.values():
        if entity in session:
            session.expunge(entity)


def _items(world) -> list[dict]:
    return [
        {
            "reservation_id": "R-1",
            "label": "Brackets",
            "part_number": "BR-100",
            "requested_by_id": str(world["planner"].id),
        }
    ]


def test_restricted_record_named_by_id_is_not_found(
    db_session: Session, project: Project, member: User
) -> None:
    world = _world(db_session, project)
    keys = define_dimension(db_session, project, "item_link_access", ["staff"])
    restrict_entity(db_session, keys, world["planner"].id, "staff")
    ids = _items(world)
    _forget(db_session, world)

    with _as(project, member) as principal:
        with pytest.raises(
            OperationValidationError, match="requested_by_id: person .* was not found"
        ):
            _resolve(db_session, project, ids)
        grant_principal(db_session, keys, principal, "staff")
        (row,) = _resolve(db_session, project, ids)

    assert [str(entity.id) for entity in row][1] == ids[0]["requested_by_id"]


def test_restricted_record_named_by_key_is_not_matched(
    db_session: Session, project: Project, member: User
) -> None:
    world = _world(db_session, project)
    keys = define_dimension(db_session, project, "item_link_key_access", ["staff"])
    restrict_entity(db_session, keys, world["bracket"].id, "staff")
    ids = _items(world)
    _forget(db_session, world)

    with _as(project, member):
        with pytest.raises(OperationValidationError, match="part_number: no part has"):
            _resolve(db_session, project, ids)
