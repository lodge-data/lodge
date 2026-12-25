"""Governed direct observations before their source is mapped to an owner."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, func, or_
from sqlmodel import Session, col, select

from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.modules.ontology.timeseries.direct_access import (
    admitted_direct_fields,
    assert_direct_current,
)
from backend.modules.ontology.timeseries.resolution_sources import source_owners
from backend.modules.permissions.data_access.rules import AccessOperation


def _aware_utc(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def list_direct_observations(
    session: Session,
    *,
    entity_ids: list[uuid.UUID],
    tenant_id: uuid.UUID | None,
    property_name: str | None = None,
    property_names: frozenset[str] | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int | None = None,
    owners: Mapping[uuid.UUID, set[uuid.UUID]] | None = None,
    operation: AccessOperation = "read",
) -> list[EntityTimeSeriesObservation]:
    """Direct observations of ``entity_ids`` and their resolution members.

    ``owners`` is ``source_owners`` for exactly these entities and tenant,
    each in its own project, when the caller already resolved it for another
    source lookup.
    """
    if not entity_ids or property_names == frozenset():
        return []
    statement = select(EntityTimeSeriesObservation)
    if tenant_id is not None:
        statement = statement.where(EntityTimeSeriesObservation.tenant_id == tenant_id)
    # Use only the tenant index for this empty-storage check. Adding property
    # or time predicates here could scan unrelated histories before identity
    # selection. A positive result retains the full governed read below.
    if not session.scalar(select(statement.exists())):
        return []
    if property_name is not None:
        statement = statement.where(EntityTimeSeriesObservation.property_name == property_name)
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
    if owners is None:
        owners = source_owners(session, entity_ids=entity_ids, tenant_id=tenant_id)
    statement = statement.where(
        col(EntityTimeSeriesObservation.entity_id).in_(tuple(owners))
    ).order_by(
        func.coalesce(
            EntityTimeSeriesObservation.valid_from,
            EntityTimeSeriesObservation.observed_at,
        ),
        col(EntityTimeSeriesObservation.id),
    )
    # ``limit`` counts what the caller receives: replays of one assertion
    # collapse, so the ordered source is read page by page until the limit
    # is filled or the history runs out.
    seen: set[tuple[Any, ...]] = set()
    observations: list[EntityTimeSeriesObservation] = []
    used: set[tuple[uuid.UUID, str]] = set()
    offset = 0
    while True:
        page = statement if limit is None else statement.offset(offset).limit(limit)
        rows = list(session.scalars(page).all())
        allowed = admitted_direct_fields(
            session,
            source_ids={row.entity_id for row in rows},
            property_names={row.property_name for row in rows},
            operation=operation,
        )
        admitted = [row for row in rows if row.property_name in allowed.get(row.entity_id, set())]
        used.update((row.entity_id, row.property_name) for row in admitted)
        _collect_owner_observations(admitted, owners=owners, seen=seen, into=observations)
        if limit is not None and len(observations) >= limit:
            assert_direct_current(session, used, operation)
            return observations[:limit]
        if limit is None or len(rows) < limit:
            assert_direct_current(session, used, operation)
            return observations
        offset += limit


def _collect_owner_observations(
    rows: list[EntityTimeSeriesObservation],
    *,
    owners: Mapping[uuid.UUID, set[uuid.UUID]],
    seen: set[tuple[Any, ...]],
    into: list[EntityTimeSeriesObservation],
) -> None:
    """Append each row once per owner, skipping replays of one assertion.

    Merged duplicates may each hold the same source assertion (same dedup
    key, instant and value). Rows stay where they were written; the owner
    sees that assertion once.
    """
    for row in rows:
        for owner_id in sorted(owners.get(row.entity_id, ())):
            replay_key = (
                owner_id,
                row.property_name,
                row.deduplication_key,
                row.observed_at,
                row.valid_from,
                row.valid_to,
                json.dumps(row.value, sort_keys=True, default=str),
            )
            if replay_key in seen:
                continue
            seen.add(replay_key)
            into.append(
                row if owner_id == row.entity_id else row.model_copy(update={"entity_id": owner_id})
            )
