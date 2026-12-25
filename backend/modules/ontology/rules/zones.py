"""Waking rules on geofence occupancy: entered, exited, dwelt.

The other three sweeps in ``dispatch.py`` are woken by something Lodge wrote --
a domain event, a state timestamp, a cron bucket. This one is woken by the
world having moved while nothing was written at all: a truck's placement
changed, no state machine advanced, and the only way to notice is to ask where
things are now and compare it to where they were.

That comparison is ``geo/occupancy.sweep_geofence_occupancies``, which returns
the DIFFERENCES rather than the state. This module turns those differences into
firings, in the same transaction, and the atomicity is the delivery guarantee:

- the pass commits, and the stay plus its claimed firing land together
- the pass dies, and neither landed, so the next pass detects the same change
  and derives the SAME occurrence key from the same ``entered_at``

So there is no cursor here and no lookback window, and neither is missing.
``dispatch.py`` needs a watermark because it reads an append-only event log it
does not write; this sweep writes the very rows it reads.

``zone_dwell`` is the exception and it is the one that genuinely needs the
occurrence key: it re-evaluates every open stay past its threshold on every
tick, so without the key "sat here three days" would fire once per tick for as
long as the container sat there.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.operational_rules import OperationalRule
from backend.modules.ontology.geo.occupancy import (
    OccupancyChange,
    open_occupancies,
    sweep_geofence_occupancies,
)
from backend.modules.ontology.rules.evaluate import evaluate_rule, rules_for_trigger
from backend.modules.ontology.rules.occurrence import (
    zone_dwell_key,
    zone_entered_key,
    zone_exited_key,
)

#: Bound on how many open stays one dwell rule evaluates per pass, matching the
#: other sweeps' per-rule bound.
_MAX_DWELL_TARGETS = 500

ZONE_TRIGGER_KINDS: tuple[str, ...] = ("zone_entered", "zone_exited", "zone_dwell")


def sweep_zone_rules_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """Reconcile every fence, then fire the zone rules the diff woke.

    Reconciliation runs unconditionally, even when the project has no zone
    rules at all. That is on purpose: the occupancy table is the answer to "who
    is in the yard right now", which an operator reads directly, and letting it
    go stale until somebody happened to author a rule would mean the first rule
    ever written fires an "entered" for every asset that had been sitting there
    for weeks.
    """

    moment = now or datetime.now(timezone.utc)
    sweep = sweep_geofence_occupancies(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        now=moment,
    )
    counts = {
        "fired": 0,
        "skipped": 0,
        "geofences": sweep.geofences,
        "zone_entered": len(sweep.entered),
        "zone_exited": len(sweep.exited),
        "zone_stale": len(sweep.truncated_geofences) + len(sweep.unreadable_geofences),
    }

    for trigger_kind, changes in (
        ("zone_entered", sweep.entered),
        ("zone_exited", sweep.exited),
    ):
        _fire_edge_rules(
            session,
            project_id=project_id,
            trigger_kind=trigger_kind,
            changes=changes,
            counts=counts,
        )
    _fire_dwell_rules(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        now=moment,
        counts=counts,
    )
    return counts


def _fire_edge_rules(
    session: Session,
    *,
    project_id: uuid.UUID,
    trigger_kind: str,
    changes: list[OccupancyChange],
    counts: dict[str, int],
) -> None:
    """Fire entered/exited rules for the stays that just opened or closed."""

    if not changes:
        return
    rules = rules_for_trigger(session, project_id=project_id, trigger_kind=trigger_kind)
    if not rules:
        return
    key_for = zone_entered_key if trigger_kind == "zone_entered" else zone_exited_key
    entities = _entities_by_id(session, [change.entity_id for change in changes])
    for rule in rules:
        fence_id = _rule_geofence_id(rule)
        if fence_id is None:
            continue
        for change in changes:
            if change.geofence_entity_id != fence_id:
                continue
            if change.entity_type != rule.entity_type:
                continue
            entity = entities.get(change.entity_id)
            if entity is None:
                continue
            result = evaluate_rule(
                session,
                rule=rule,
                entity=entity,
                occurrence_key=key_for(
                    geofence_id=fence_id,
                    entity_id=change.entity_id,
                    entered_at=change.entered_at,
                ),
                # The rule author binds parameters off the crossing itself, so
                # "notify the yard that TRUCK-14 arrived at 06:12" needs no
                # second lookup. ``entered_at`` is the stay's start on both
                # edges, which is what makes an exit attributable to the arrival
                # it ended.
                event_payload={
                    "geofence_id": str(fence_id),
                    "entity_id": str(change.entity_id),
                    "entered_at": change.entered_at.isoformat(),
                    "exited_at": (
                        change.exited_at.isoformat() if change.exited_at else None
                    ),
                    "trigger_kind": trigger_kind,
                },
            )
            counts["fired" if result.fired else "skipped"] += 1


def _fire_dwell_rules(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    now: datetime,
    counts: dict[str, int],
) -> None:
    """Fire dwell rules for stays that have run past their threshold.

    This is "a container has sat in quarantine for three days" and it reads the
    OPEN stays, not the diff: nothing changed on the tick it crosses the
    threshold, which is exactly why it cannot be an edge.
    """

    for rule in rules_for_trigger(
        session, project_id=project_id, trigger_kind="zone_dwell"
    ):
        fence_id = _rule_geofence_id(rule)
        threshold_seconds = int((rule.trigger_config or {}).get("threshold_seconds") or 0)
        if fence_id is None or threshold_seconds <= 0:
            continue
        cutoff = now - timedelta(seconds=threshold_seconds)
        rows = [
            row
            for row in open_occupancies(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                geofence_entity_id=fence_id,
            )
            if row.entered_at <= cutoff
        ][:_MAX_DWELL_TARGETS]
        if not rows:
            continue
        entities = _entities_by_id(session, [row.entity_id for row in rows])
        for row in rows:
            entity = entities.get(row.entity_id)
            if entity is None or entity.entity_type != rule.entity_type:
                continue
            result = evaluate_rule(
                session,
                rule=rule,
                entity=entity,
                occurrence_key=zone_dwell_key(
                    geofence_id=fence_id,
                    entity_id=row.entity_id,
                    entered_at=row.entered_at,
                    threshold_seconds=threshold_seconds,
                ),
                event_payload={
                    "geofence_id": str(fence_id),
                    "entity_id": str(row.entity_id),
                    "entered_at": row.entered_at.isoformat(),
                    "dwell_seconds": int((now - row.entered_at).total_seconds()),
                    "threshold_seconds": threshold_seconds,
                    "trigger_kind": "zone_dwell",
                },
            )
            counts["fired" if result.fired else "skipped"] += 1


def _rule_geofence_id(rule: OperationalRule) -> uuid.UUID | None:
    """The fence a zone rule watches.

    ``None`` for an unparseable id rather than a raise: one malformed rule must
    not stop the other fences in the project from being swept, and the rule's
    own authoring path already rejects a missing ``geofence_id``.
    """

    raw = (rule.trigger_config or {}).get("geofence_id")
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


def _entities_by_id(
    session: Session, entity_ids: list[uuid.UUID]
) -> dict[uuid.UUID, Entity]:
    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    rows = session.exec(select(Entity).where(col(Entity.id).in_(ids))).all()
    return {row.id: row for row in rows}


__all__ = ["ZONE_TRIGGER_KINDS", "sweep_zone_rules_for_project"]
