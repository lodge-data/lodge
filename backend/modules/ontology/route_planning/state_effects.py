"""Projected object-state effects from approved route visits."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class PlannedStopStateEffect:
    entity_id: uuid.UUID
    state: str
    entered_at: datetime
    plan_id: str


def planned_stop_state_effects(
    route: dict[str, Any] | None,
    *,
    visible_entity_ids: set[uuid.UUID],
    start: datetime,
    end: datetime,
) -> list[PlannedStopStateEffect]:
    """Return declared visit effects inside a replay window.

    Effects are projections and never mutate the live object-state row. A plan
    must declare one resulting state and a road-backed scheduled stop; missing
    declarations produce no effect rather than an invented business outcome.
    """

    if not route or route.get("road_backed") is not True:
        return []
    state = str(route.get("stop_resulting_state") or "").strip()
    plan_id = str(route.get("operation_run_id") or route.get("plan_id") or "").strip()
    stops = route.get("stops")
    if not state or not plan_id or not isinstance(stops, list):
        return []
    effects: list[PlannedStopStateEffect] = []
    for stop in stops:
        if not isinstance(stop, dict):
            continue
        try:
            entity_id = uuid.UUID(str(stop.get("id")))
            entered_at = datetime.fromisoformat(
                str(stop.get("departure_at")).replace("Z", "+00:00")
            )
        except (TypeError, ValueError):
            continue
        if entered_at.tzinfo is None:
            continue
        entered_at = entered_at.astimezone(timezone.utc)
        if entity_id in visible_entity_ids and start < entered_at <= end:
            effects.append(
                PlannedStopStateEffect(
                    entity_id=entity_id,
                    state=state,
                    entered_at=entered_at,
                    plan_id=plan_id,
                )
            )
    return sorted(effects, key=lambda effect: (effect.entered_at, str(effect.entity_id)))


__all__ = ["PlannedStopStateEffect", "planned_stop_state_effects"]
