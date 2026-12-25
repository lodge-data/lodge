"""Bounded discovery of owners that require direct-observation fallback."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.modules.ontology.timeseries.resolution_sources import source_owners


def list_direct_observation_owner_ids(
    session: Session,
    *,
    entity_ids: list[uuid.UUID],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    property_names: frozenset[str] | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> set[uuid.UUID]:
    """Return requested owners with a matching direct observation.

    Summary reads use this bounded discovery query to keep direct/legacy
    fallback scoped to affected owners without loading complete rows first.
    """
    if not entity_ids or property_names == frozenset():
        return set()
    owners = source_owners(session, entity_ids=entity_ids, tenant_id=tenant_id)
    source_ids = set(owners)
    if not source_ids:
        return set()
    statement = select(EntityTimeSeriesObservation.entity_id).where(
        col(EntityTimeSeriesObservation.entity_id).in_(tuple(source_ids))
    )
    if tenant_id is not None:
        statement = statement.where(EntityTimeSeriesObservation.tenant_id == tenant_id)
    if project_id is not None:
        statement = statement.where(EntityTimeSeriesObservation.project_id == project_id)
    if property_names is not None:
        statement = statement.where(
            col(EntityTimeSeriesObservation.property_name).in_(property_names)
        )
    if start is not None or end is not None:
        lower = _aware_utc(start) if start is not None else None
        upper = _aware_utc(end) if end is not None else None
        interval_conditions: list[Any] = [col(EntityTimeSeriesObservation.valid_from).is_not(None)]
        point_conditions: list[Any] = [col(EntityTimeSeriesObservation.valid_from).is_(None)]
        if lower is not None:
            interval_conditions.append(
                or_(
                    col(EntityTimeSeriesObservation.valid_to).is_(None),
                    col(EntityTimeSeriesObservation.valid_to) >= lower,
                )
            )
            point_conditions.append(col(EntityTimeSeriesObservation.observed_at) >= lower)
        if upper is not None:
            interval_conditions.append(col(EntityTimeSeriesObservation.valid_from) <= upper)
            point_conditions.append(col(EntityTimeSeriesObservation.observed_at) <= upper)
        statement = statement.where(or_(and_(*interval_conditions), and_(*point_conditions)))
    matching_sources = set(session.exec(statement).all())
    return {
        owner_id
        for source_id in matching_sources
        for owner_id in owners.get(source_id, ())
    }


def _aware_utc(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


__all__ = ["list_direct_observation_owner_ids"]
