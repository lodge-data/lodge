"""Reconcile who is inside each fence, and report only what changed.

Containment is a pure function of the current placements. This module turns
that snapshot into EVENTS by diffing it against the open occupancy rows: the
entities newly inside opened a stay, the entities no longer inside closed one,
and everything else is a stay continuing, which is not news.

Containment is delegated to ``geo/containment.region_candidates`` plus
``refine_candidates``, the same two stages the drawn lasso runs, because a fence
that decided "inside" differently from the lasso an operator draws to check it
produces alerts nobody can reproduce.

MAIN-SCOPED BY CONSTRUCTION. The sweep is driven from
``ops/tasks/system/operational_rules``, which pins ``selected_branch_scope(None)``
around every project, so every occupancy this module writes is a Main row. That
is deliberate rather than incidental: inside a branch the write guard refuses to
mutate a Main-owned row, so a branch sweep would have to fork a branch-owned
occupancy per fence per entity and the two sweeps would then disagree about
whether the truck had "entered" -- twice, once per scope. A branch is for
changing the ontology, not for re-observing the world.

Readers can stand anywhere, though, and :func:`open_occupancies` is the one
read they go through. ``geofence_occupancies`` is NOT in
``EXACT_BRANCH_SCOPE_TABLES``, so the ambient listener applies the OVERLAY --
Main's rows and the branch's -- and a branch that has its own row for a stay
would match both, returning the stay twice. That anti-join is spelled out
below, the same overlay-shadowing helper used by
``timeseries/source_refs.list_entity_timeseries_refs`` for the same reason.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional, Sequence

from sqlmodel import Session, col, not_, select

from backend.core.ontology.branch_scope import (
    branch_scope_sql_params,
    current_project_branch_id,
)
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.geofence_occupancies import GeofenceOccupancy
from backend.modules.ontology.geo.containment import (
    GEO_REGION_CANDIDATE_CAP,
    refine_candidates,
    region_candidates,
)
from backend.modules.ontology.geo.geofences import (
    GEOFENCE_BOUNDARY_PROPERTY,
    GEOFENCE_ENTITY_TYPE,
)
from backend.modules.ontology.geo.polygon import (
    PolygonError,
    PolygonSupportUnavailableError,
    decode_request_polygon,
)

#: How many fences one sweep pass reconciles. A bound on the pass, not on the
#: project: the next tick picks up where ordering left off, and every fence is
#: reconciled from scratch each time it is visited, so a skipped fence is late
#: rather than wrong.
GEOFENCE_SWEEP_LIMIT = 500


@dataclass(frozen=True)
class OccupancyChange:
    """One stay that started or ended on this pass."""

    geofence_entity_id: uuid.UUID
    entity_id: uuid.UUID
    entity_type: str
    entered_at: datetime
    exited_at: datetime | None = None


@dataclass
class OccupancySweep:
    """What one project-wide reconciliation pass found."""

    entered: list[OccupancyChange] = field(default_factory=list)
    exited: list[OccupancyChange] = field(default_factory=list)
    geofences: int = 0
    still_inside: int = 0
    #: Fences whose candidate probe hit the cap. Reported rather than swallowed:
    #: a fence over the cap is answering about a truncated candidate set, which
    #: would look exactly like assets having left.
    truncated_geofences: list[uuid.UUID] = field(default_factory=list)
    #: Fences whose stored boundary no longer decodes. Also reported: a fence
    #: that silently reconciles to "nobody inside" would fire an exit for every
    #: occupant it had.
    unreadable_geofences: list[uuid.UUID] = field(default_factory=list)


def sweep_geofence_occupancies(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    now: datetime | None = None,
) -> OccupancySweep:
    """Bring every fence's occupancy rows in line with where things are now.

    Returns the differences, not the state. The caller fires rules off the
    returned lists IN THE SAME TRANSACTION, which is what makes at-least-once
    delivery safe without a cursor: if the transaction commits, the stay is
    open (or closed) and its firing is claimed together with it; if it does
    not, nothing moved and the next pass detects the same change again and
    produces the same occurrence key.
    """

    moment = now or utcnow()
    result = OccupancySweep()
    for fence in _active_geofences(session, project_id=project_id, tenant_id=tenant_id):
        polygon = _fence_polygon(fence)
        if polygon is None:
            result.unreadable_geofences.append(fence.id)
            continue
        result.geofences += 1
        params: dict[str, Any] = {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "min_mention_count": 1,
            "min_lon": polygon.bounds[0],
            "min_lat": polygon.bounds[1],
            "max_lon": polygon.bounds[2],
            "max_lat": polygon.bounds[3],
            "candidate_limit": GEO_REGION_CANDIDATE_CAP + 1,
            "exclude_entity_types": [GEOFENCE_ENTITY_TYPE],
            **branch_scope_sql_params(),
        }
        candidates = region_candidates(
            session,
            params,
            entity_type_filter=False,
            # The sweep is the system, not a caller: a safety rule must not go
            # blind on a protected asset. See containment.region_candidates.
            exclude_entity_types=True,
        )
        if len(candidates) > GEO_REGION_CANDIDATE_CAP:
            # Refused, not truncated. Reconciling against a short candidate
            # list would close every occupancy past the cap and fire an exit
            # for each -- a fence "emptying" because it got busy.
            result.truncated_geofences.append(fence.id)
            continue
        inside = dict(refine_candidates(candidates, polygon))
        changes = _reconcile_one_fence(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            fence_id=fence.id,
            inside=inside,
            now=moment,
        )
        result.entered.extend(changes[0])
        result.exited.extend(changes[1])
        result.still_inside += changes[2]
    return result


def _reconcile_one_fence(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    fence_id: uuid.UUID,
    inside: dict[uuid.UUID, str],
    now: datetime,
) -> tuple[list[OccupancyChange], list[OccupancyChange], int]:
    """Diff one fence's open stays against who is inside it right now."""

    entered: list[OccupancyChange] = []
    exited: list[OccupancyChange] = []
    still = 0
    open_rows = open_occupancies(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        geofence_entity_id=fence_id,
    )
    open_by_entity = {row.entity_id: row for row in open_rows}

    for entity_id, entity_type in inside.items():
        existing = open_by_entity.get(entity_id)
        if existing is not None:
            # Still here. ``last_seen_at`` moves and nothing else does --
            # ``entered_at`` is the stay's identity and the dwell index, so
            # touching it here would reset every dwell clock every sweep.
            existing.last_seen_at = now
            session.add(existing)
            still += 1
            continue
        row = GeofenceOccupancy(
            tenant_id=tenant_id,
            project_id=project_id,
            geofence_entity_id=fence_id,
            entity_id=entity_id,
            entered_at=now,
            last_seen_at=now,
            project_branch_id=current_project_branch_id(),
        )
        session.add(row)
        entered.append(
            OccupancyChange(
                geofence_entity_id=fence_id,
                entity_id=entity_id,
                entity_type=entity_type,
                entered_at=now,
            )
        )

    departed = [row for entity_id, row in open_by_entity.items() if entity_id not in inside]
    # Types are read from ``entities`` in one batch rather than denormalized
    # onto the occupancy: a remembered type goes stale the moment the entity is
    # reclassified, and the rule match is on type.
    departed_types = _entity_types(session, [row.entity_id for row in departed])
    for row in departed:
        # ``last_seen_at`` is deliberately left where it was. It records when
        # containment was last CONFIRMED, and the entity was not inside on this
        # pass; advancing it would make every closed stay look freshly observed.
        row.exited_at = now
        session.add(row)
        exited.append(
            OccupancyChange(
                geofence_entity_id=fence_id,
                entity_id=row.entity_id,
                entity_type=departed_types.get(row.entity_id, ""),
                entered_at=row.entered_at,
                exited_at=now,
            )
        )
    session.flush()
    return entered, exited, still


def open_occupancies(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    geofence_entity_id: uuid.UUID | None = None,
    entity_id: uuid.UUID | None = None,
) -> list[GeofenceOccupancy]:
    """Every stay currently open in the caller's scope, each counted ONCE.

    The anti-join is the load-bearing part. ``geofence_occupancies`` is not in
    ``EXACT_BRANCH_SCOPE_TABLES``, so the ambient listener adds the overlay
    (Main's rows plus the scope branch's rows) and nothing else. Standing in a
    branch that has forked a stay, BOTH rows satisfy that predicate and the
    same occupancy comes back twice -- which a naive ``count() > 0`` test
    passes and a dwell rule reads as two occupants.

    ``NOT EXISTS`` over the branch's own row, keyed on the stay's identity
    (fence, entity), drops the Main row wherever the branch has replaced it.
    The subquery carries no filter beyond that identity and the open predicate:
    a branch row shadows its Main counterpart whatever else it says.
    """

    statement = (
        select(GeofenceOccupancy)
        .where(col(GeofenceOccupancy.project_id) == project_id)
        .where(_tenant_clause(tenant_id))
        .where(col(GeofenceOccupancy.exited_at).is_(None))
    )
    if geofence_entity_id is not None:
        statement = statement.where(col(GeofenceOccupancy.geofence_entity_id) == geofence_entity_id)
    if entity_id is not None:
        statement = statement.where(col(GeofenceOccupancy.entity_id) == entity_id)

    scope = current_project_branch_id()
    if scope is not None:
        shadow = GeofenceOccupancy.__table__.alias("shadow")  # type: ignore[attr-defined]
        statement = statement.where(
            not_(
                main_owned_clause(GeofenceOccupancy)
                & select(shadow.c.id)
                .where(shadow.c.geofence_entity_id == col(GeofenceOccupancy.geofence_entity_id))
                .where(shadow.c.entity_id == col(GeofenceOccupancy.entity_id))
                .where(shadow.c.project_branch_id == scope)
                .where(shadow.c.exited_at.is_(None))
                .exists()
            )
        )
    return list(session.exec(statement).all())


def _tenant_clause(tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return col(GeofenceOccupancy.tenant_id).is_(None)
    return col(GeofenceOccupancy.tenant_id) == tenant_id


def _active_geofences(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> Sequence[Entity]:
    statement = (
        select(Entity)
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.entity_type) == GEOFENCE_ENTITY_TYPE)
        .where(col(Entity.archived_at).is_(None))
        .order_by(col(Entity.id))
        .limit(GEOFENCE_SWEEP_LIMIT)
    )
    if tenant_id is None:
        statement = statement.where(col(Entity.tenant_id).is_(None))
    else:
        statement = statement.where(col(Entity.tenant_id) == tenant_id)
    return list(session.exec(statement).all())


def _fence_polygon(fence: Entity) -> Optional[Any]:
    """The fence's ring, through the SAME decoder the drawn lasso uses.

    Re-decoded rather than trusted, even though it was blessed on write: a
    property is editable through the ordinary entity surfaces, so the boundary
    on disk is not guaranteed to still be the one ``create_geofence`` accepted.
    Returning ``None`` for an unreadable ring is what lets the caller report the
    fence as unreadable instead of reconciling it to "nobody inside", which
    would fire an exit for every occupant it had.
    """

    boundary = (fence.properties or {}).get(GEOFENCE_BOUNDARY_PROPERTY)
    if not isinstance(boundary, (dict, str, bytes)):
        return None
    try:
        return decode_request_polygon(boundary)
    except (PolygonError, PolygonSupportUnavailableError):
        return None


def _entity_types(session: Session, entity_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    rows = session.exec(select(Entity.id, Entity.entity_type).where(col(Entity.id).in_(ids))).all()
    return {row[0]: str(row[1] or "") for row in rows}


__all__ = [
    "GEOFENCE_SWEEP_LIMIT",
    "OccupancyChange",
    "OccupancySweep",
    "open_occupancies",
    "sweep_geofence_occupancies",
]
