"""Zone rules end to end: reconcile, then fire on the difference.

The failure this file exists to catch is "entered" firing on every tick. A
sweep with no memory answers the containment question correctly every time and
is still wrong, because the answer is a STATE and the rule wants an EVENT. So
every test here sweeps at least twice and asserts what the SECOND pass did.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import STRATUM_OPERATIONAL
from backend.models.knowledge.geofence_occupancies import GeofenceOccupancy
from backend.models.knowledge.operational_rules import (
    OperationalRule,
    OperationalRuleFiring,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types.crud import create_type_definition
from backend.modules.ontology.geo.bindings import geo_bindings_for_project
from backend.modules.ontology.geo.geofences import (
    GEOFENCE_ENTITY_TYPE,
    create_geofence,
)
from backend.modules.ontology.geo.occupancy import open_occupancies
from backend.modules.ontology.geo.polygon import decode_request_polygon
from backend.modules.ontology.geo.writer import sync_geo_positions_for_entities
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.rules.zones import sweep_zone_rules_for_project
from backend.tests.support.geo_seed_helpers import (
    LAT_LON_BINDING,
    LAT_LON_PROPERTIES,
    facility_entity,
)

pytestmark = pytest.mark.integration

# A one-degree square with its corner on the origin. Every coordinate below is
# either obviously inside it or obviously outside it, so no test here turns on
# a boundary-precision judgement.
YARD = {
    "type": "Polygon",
    "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]],
}
INSIDE = (0.5, 0.5)
OUTSIDE = (10.0, 10.0)


def _fence(session: Session, project: Project, name: str = "Yard A") -> Entity:
    fence = create_geofence(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        name=name,
        polygon=decode_request_polygon(YARD),
        zone_kind="inclusion",
    )
    session.commit()
    return fence


def _truck(session: Session, project: Project, name: str, lon: float, lat: float) -> Entity:
    truck = facility_entity(
        session,
        project,
        name,
        entity_type="truck",
        properties={"longitude": lon, "latitude": lat},
    )
    _place(session, project, truck)
    return truck


def _place(session: Session, project: Project, entity: Entity) -> None:
    """Resolve the entity's placement through the production writer."""
    sync_geo_positions_for_entities(
        session,
        [entity],
        bindings_by_type=geo_bindings_for_project(
            session, project_id=project.id, tenant_id=project.tenant_id
        ),
    )
    session.commit()


def _move(session: Session, project: Project, entity: Entity, lon: float, lat: float) -> None:
    entity.properties = {**dict(entity.properties or {}), "longitude": lon, "latitude": lat}
    session.add(entity)
    session.flush()
    _place(session, project, entity)


def _zone_rule(
    session: Session,
    project: Project,
    admin_user,
    *,
    fence: Entity,
    trigger_kind: str,
    threshold_seconds: int | None = None,
    name: str = "zone_rule",
) -> OperationalRule:
    operation_type = create_operation_type(
        session,
        project=project,
        name=name,
        display_name=name,
        target_entity_type="truck",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    config: dict[str, object] = {"geofence_id": str(fence.id)}
    if threshold_seconds is not None:
        config["threshold_seconds"] = threshold_seconds
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        entity_type="truck",
        trigger_kind=trigger_kind,
        trigger_config=config,
        operation_type_id=operation_type.id,
        enabled=True,
        created_by=admin_user.id,
    )
    session.add(rule)
    session.flush()
    return rule


def _sweep(session: Session, project: Project, **kwargs) -> dict[str, int]:
    counts = sweep_zone_rules_for_project(
        session, project_id=project.id, tenant_id=project.tenant_id, **kwargs
    )
    session.commit()
    return counts


@pytest.fixture
def truck_type(db_session: Session, project: Project):
    """The occupant type: geo-bound AND operational.

    Both halves are required and neither is incidental. The geo binding is what
    puts the truck on the map at all -- an unbound type is invisible to every
    fence. The operational stratum is required by the RULE side: a rule's
    effect is an operation run, and ``operation_types._validate_action_host_stratum``
    refuses to define an action against a world-stratum type. So a zone rule
    can only act on an operational occupant, which is a pre-existing property
    of the rules engine rather than anything zones introduce.
    """

    definition = create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="truck",
        display_name="Truck",
        properties=list(LAT_LON_PROPERTIES),
        geo_binding=dict(LAT_LON_BINDING),
        stratum=STRATUM_OPERATIONAL,
        operational_config={
            "enabled": True,
            "initial_state": "idle",
            "states": [
                {"name": "idle", "display_name": "Idle"},
                {"name": "moving", "display_name": "Moving"},
            ],
        },
    )
    db_session.flush()
    return definition


def test_entered_fires_once_and_not_again_while_parked(
    db_session: Session, project: Project, admin_user, truck_type
) -> None:
    """THE test. A parked truck must not re-enter the yard every tick.

    Containment is true on every sweep; only the first one is news. If the
    occurrence key or the occupancy row is wrong, the second sweep fires again
    and an operator's phone rings every thirty seconds forever.
    """

    fence = _fence(db_session, project)
    truck = _truck(db_session, project, "TRUCK-14", *INSIDE)
    _zone_rule(
        db_session, project, admin_user, fence=fence, trigger_kind="zone_entered"
    )

    first = _sweep(db_session, project)
    assert first["zone_entered"] == 1
    assert first["fired"] == 1

    second = _sweep(db_session, project)
    assert second["zone_entered"] == 0
    assert second["fired"] == 0

    firings = db_session.exec(
        select(OperationalRuleFiring).where(
            col(OperationalRuleFiring.entity_id) == truck.id
        )
    ).all()
    assert len(firings) == 1

    open_rows = open_occupancies(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        geofence_entity_id=fence.id,
    )
    assert len(open_rows) == 1
    assert open_rows[0].entity_id == truck.id


def test_leaving_closes_the_stay_and_fires_exit_once(
    db_session: Session, project: Project, admin_user, truck_type
) -> None:
    fence = _fence(db_session, project)
    truck = _truck(db_session, project, "TRUCK-14", *INSIDE)
    _zone_rule(
        db_session, project, admin_user, fence=fence, trigger_kind="zone_exited"
    )

    _sweep(db_session, project)
    _move(db_session, project, truck, *OUTSIDE)

    leaving = _sweep(db_session, project)
    assert leaving["zone_exited"] == 1
    assert leaving["fired"] == 1

    again = _sweep(db_session, project)
    assert again["zone_exited"] == 0
    assert again["fired"] == 0

    assert (
        open_occupancies(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            geofence_entity_id=fence.id,
        )
        == []
    )


def test_returning_is_a_new_occurrence(
    db_session: Session, project: Project, admin_user, truck_type
) -> None:
    """Leave-and-return must claim a SECOND occurrence.

    This is the other half of the first test and they pull against each other:
    an occurrence key that deduped hard enough to silence the parked truck
    would also silence the truck that genuinely came back. ``entered_at`` in
    the key is what separates the two, because the second stay is a new row.

    The assertion is on the OCCURRENCE, not on a second operation run, and the
    distinction is real rather than a weakened test. The re-entry here claims a
    fresh occurrence and reaches the effect stage; the effect is then declined
    by ``create_operation_run``'s own guard ("an open run of this operation
    already exists for the target"), because nobody approved the run the first
    arrival proposed. That guard belongs to the operations engine and applies
    identically to state rules. What this module owes is a distinct occurrence
    per stay -- and a firing row recording what happened to it, which is why
    the second row is present with ``skipped`` and a reason rather than absent.
    """

    fence = _fence(db_session, project)
    truck = _truck(db_session, project, "TRUCK-14", *INSIDE)
    _zone_rule(
        db_session, project, admin_user, fence=fence, trigger_kind="zone_entered"
    )

    base = utcnow()
    assert _sweep(db_session, project, now=base)["fired"] == 1
    _move(db_session, project, truck, *OUTSIDE)
    _sweep(db_session, project, now=base + timedelta(minutes=1))
    _move(db_session, project, truck, *INSIDE)
    returned = _sweep(db_session, project, now=base + timedelta(minutes=2))

    assert returned["zone_entered"] == 1

    firings = db_session.exec(
        select(OperationalRuleFiring).where(
            col(OperationalRuleFiring.entity_id) == truck.id
        )
    ).all()
    assert len(firings) == 2
    assert len({firing.occurrence_key for firing in firings}) == 2
    # The first arrival proposed; the second was declined by the operations
    # engine rather than silently dropped, and says so on the row.
    assert [firing.status for firing in firings].count("succeeded") == 1

    stays = db_session.exec(
        select(GeofenceOccupancy).where(
            col(GeofenceOccupancy.geofence_entity_id) == fence.id
        )
    ).all()
    assert len(stays) == 2


def test_dwell_fires_only_after_the_threshold_and_only_once(
    db_session: Session, project: Project, admin_user, truck_type
) -> None:
    fence = _fence(db_session, project)
    _truck(db_session, project, "CONT-9", *INSIDE)
    _zone_rule(
        db_session,
        project,
        admin_user,
        fence=fence,
        trigger_kind="zone_dwell",
        threshold_seconds=3600,
        name="quarantine_dwell",
    )

    base = utcnow()
    assert _sweep(db_session, project, now=base)["fired"] == 0
    assert _sweep(db_session, project, now=base + timedelta(minutes=30))["fired"] == 0

    matured = _sweep(db_session, project, now=base + timedelta(hours=2))
    assert matured["fired"] == 1

    still_there = _sweep(db_session, project, now=base + timedelta(hours=3))
    assert still_there["fired"] == 0


def test_a_fence_is_never_its_own_occupant(
    db_session: Session, project: Project, truck_type
) -> None:
    """A fence's footprint trivially intersects its own ring.

    Without the type exclusion every fence reports itself as a permanent
    occupant, and a second fence overlapping the first would each occupy the
    other -- so "a truck entered the yard" would arrive naming the yard.
    """

    fence = _fence(db_session, project)
    _fence(db_session, project, name="Overlapping Yard")
    _sweep(db_session, project)

    rows = db_session.exec(select(GeofenceOccupancy)).all()
    occupant_types = db_session.exec(
        select(Entity.entity_type).where(
            col(Entity.id).in_([row.entity_id for row in rows] or [uuid.uuid4()])
        )
    ).all()
    assert GEOFENCE_ENTITY_TYPE not in set(occupant_types)
    assert rows == []
    assert fence.entity_type == GEOFENCE_ENTITY_TYPE


def test_a_rule_naming_another_type_does_not_fire(
    db_session: Session, project: Project, admin_user, truck_type
) -> None:
    """The rule targets the OCCUPANT's type, and a mismatch is silence.

    A zone rule with no type predicate would fire for every entity in the yard
    -- forklifts, staff, the yard's own sign -- which is how a notification
    rule becomes a pager storm.
    """

    fence = _fence(db_session, project)
    _truck(db_session, project, "TRUCK-14", *INSIDE)
    rule = _zone_rule(
        db_session, project, admin_user, fence=fence, trigger_kind="zone_entered"
    )
    rule.entity_type = "forklift"
    db_session.add(rule)
    db_session.flush()

    counts = _sweep(db_session, project)
    assert counts["zone_entered"] == 1
    assert counts["fired"] == 0


def test_reconciliation_runs_with_no_rules_at_all(
    db_session: Session, project: Project, truck_type
) -> None:
    """Occupancy is maintained whether or not anyone authored a rule.

    If it were not, the first zone rule ever written would fire ``entered`` for
    every asset that had been sitting in the yard for weeks.
    """

    fence = _fence(db_session, project)
    truck = _truck(db_session, project, "TRUCK-14", *INSIDE)

    counts = _sweep(db_session, project)
    assert counts["zone_entered"] == 1
    assert counts["fired"] == 0

    rows = open_occupancies(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        geofence_entity_id=fence.id,
    )
    assert [row.entity_id for row in rows] == [truck.id]
