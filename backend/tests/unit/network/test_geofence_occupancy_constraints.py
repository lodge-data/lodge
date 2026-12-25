"""The two ways ``geofence_occupancies`` silently produces a doubled row.

Both failures pass a naive test. The first -- a missing NULLS NOT DISTINCT --
lets a second open stay be inserted on Main, and a test that merely counted
rows would report "1 occupancy per sweep, looks right" while the sweep opened a
new one every tick. The second -- an unshadowed branch overlay -- returns one
physical stay twice to a reader standing in a branch, and a ``count() > 0``
assertion passes on both rows.

So both tests here assert the SHAPE of the failure, not the presence of a
success: the second insert must RAISE, and the shadowed read must return
EXACTLY one row whose branch id is the branch's.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.geofence_occupancies import GeofenceOccupancy
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.occupancy import open_occupancies

pytestmark = pytest.mark.integration


def _entity(session: Session, project: Project, name: str, entity_type: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _branch(session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=utcnow(),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _occupancy(
    project: Project,
    *,
    fence_id: uuid.UUID,
    entity_id: uuid.UUID,
    branch_id: uuid.UUID | None = None,
) -> GeofenceOccupancy:
    now = utcnow()
    return GeofenceOccupancy(
        tenant_id=project.tenant_id,
        project_id=project.id,
        geofence_entity_id=fence_id,
        entity_id=entity_id,
        entered_at=now,
        last_seen_at=now,
        project_branch_id=branch_id,
    )


def test_second_open_stay_on_main_is_refused(db_session: Session, project: Project) -> None:
    """The NULLS NOT DISTINCT test, and it must assert a RAISE.

    ``project_branch_id`` is NULL on Main. Under Postgres's default (nulls
    distinct) that NULL makes every Main row distinct from every other Main row
    regardless of the fence and entity columns, so this second insert would
    SUCCEED, the reconciliation would never find the stay already open, and
    every tick would mint a fresh ``entered_at``. Nothing would ever be a
    repeat entry and no dwell would ever mature.

    Remove ``postgresql_nulls_not_distinct=True`` from
    ``uq_geofence_occupancy_open`` and this test fails -- which is the only
    reason it is written as an expected exception rather than a count.
    """

    fence = _entity(db_session, project, "Yard A", "geofence")
    truck = _entity(db_session, project, "TRUCK-14", "truck")

    db_session.add(_occupancy(project, fence_id=fence.id, entity_id=truck.id))
    db_session.commit()

    db_session.add(_occupancy(project, fence_id=fence.id, entity_id=truck.id))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_a_closed_stay_does_not_block_the_next_one(
    db_session: Session, project: Project
) -> None:
    """The partial predicate half: leaving and returning must be allowed.

    The index is unique only ``WHERE exited_at IS NULL``. Without the partial
    clause the constraint above would also forbid a truck ever re-entering a
    yard it had left, which is the opposite failure and just as wrong.
    """

    fence = _entity(db_session, project, "Yard B", "geofence")
    truck = _entity(db_session, project, "TRUCK-22", "truck")

    first = _occupancy(project, fence_id=fence.id, entity_id=truck.id)
    db_session.add(first)
    db_session.commit()
    first.exited_at = utcnow()
    db_session.add(first)
    db_session.commit()

    db_session.add(_occupancy(project, fence_id=fence.id, entity_id=truck.id))
    db_session.commit()

    rows = db_session.exec(
        select(GeofenceOccupancy)
        .where(col(GeofenceOccupancy.geofence_entity_id) == fence.id)
        .where(col(GeofenceOccupancy.entity_id) == truck.id)
    ).all()
    assert len(rows) == 2
    assert sum(1 for row in rows if row.exited_at is None) == 1


def test_branch_read_shadows_the_main_stay_exactly_once(
    db_session: Session, project: Project
) -> None:
    """The overlay test, asserted as a COUNT OF ONE rather than as non-empty.

    ``geofence_occupancies`` is not in ``EXACT_BRANCH_SCOPE_TABLES``, so the
    ambient listener adds only ``project_branch_id IS NULL OR = :scope``. With
    a Main row and a branch row for the same stay, BOTH satisfy it and the
    reader gets the same occupancy twice -- one physical truck reported as two
    occupants, which a dwell rule fires on twice and which any
    ``assert rows`` test passes.

    Delete the anti-join in ``open_occupancies`` and this returns 2.
    """

    fence = _entity(db_session, project, "Quarantine", "geofence")
    container = _entity(db_session, project, "CONT-9", "container")
    branch = _branch(db_session, project, "fence-work")

    db_session.add(_occupancy(project, fence_id=fence.id, entity_id=container.id))
    db_session.commit()

    with project_branch_scope(branch.id):
        db_session.add(
            _occupancy(
                project,
                fence_id=fence.id,
                entity_id=container.id,
                branch_id=branch.id,
            )
        )
        db_session.commit()

        rows = open_occupancies(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            geofence_entity_id=fence.id,
        )
        assert len(rows) == 1
        assert rows[0].project_branch_id == branch.id

    # Main is unaffected: the branch row is invisible from Main, and the Main
    # row it shadowed is still the answer there.
    main_rows = open_occupancies(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        geofence_entity_id=fence.id,
    )
    assert len(main_rows) == 1
    assert main_rows[0].project_branch_id is None
