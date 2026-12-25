"""Governed writes and reads for sparse, directly persisted observations."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from typing import cast as typing_cast

from sqlalchemy import Float, Text, and_, cast, func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owner_of
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.models.tables.tabular_ontology import TIME_SERIES_VALUE_TYPES
from backend.modules.ontology.timeseries.direct_observations import list_direct_observations
from backend.modules.ontology.timeseries.resolution_sources import source_owners
from backend.modules.ontology.timeseries.source_refs import list_entity_timeseries_refs


def insert_entity_timeseries_observation(
    session: Session,
    *,
    entity: Entity,
    property_name: str,
    observed_at: datetime,
    value: Any,
    value_type: str,
    evidence: str,
    actor_id: uuid.UUID | None,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
    source_locator: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    value_type_cache: dict[tuple[uuid.UUID, str], str] | None = None,
) -> tuple[EntityTimeSeriesObservation, bool]:
    """Insert one sparse observation, returning the existing row on replay."""

    property_name = property_name.strip()
    value_type = value_type.strip().lower()
    evidence = evidence.strip()
    if not property_name:
        raise ValueError("property_name is required")
    if len(property_name) > 256:
        raise ValueError("property_name must not exceed 256 characters")
    if value_type not in TIME_SERIES_VALUE_TYPES:
        allowed = ", ".join(sorted(TIME_SERIES_VALUE_TYPES))
        raise ValueError(f"value_type must be one of: {allowed}")
    if not evidence:
        raise ValueError("evidence is required")
    if len(evidence) > 4000:
        raise ValueError("evidence must not exceed 4000 characters")
    observed_at = _aware_utc(observed_at)
    valid_from = _aware_utc(valid_from) if valid_from is not None else None
    valid_to = _aware_utc(valid_to) if valid_to is not None else None
    if valid_to is not None and valid_from is None:
        raise ValueError("valid_to requires valid_from")
    if valid_from is not None and valid_to is not None and valid_from > valid_to:
        raise ValueError("valid_from must be at or before valid_to")
    normalized_value = normalize_observation_value(value, value_type)
    _require_consistent_value_type(
        session,
        entity=entity,
        property_name=property_name,
        value_type=value_type,
        value_type_cache=value_type_cache,
    )
    deduplication_key = _deduplication_key(
        idempotency_key=idempotency_key,
        observed_at=observed_at,
        valid_from=valid_from,
        valid_to=valid_to,
        value=normalized_value,
        evidence=evidence,
        source_locator=source_locator,
    )
    existing = session.scalar(
        select(EntityTimeSeriesObservation)
        .where(EntityTimeSeriesObservation.entity_id == entity.id)
        .where(EntityTimeSeriesObservation.property_name == property_name)
        .where(EntityTimeSeriesObservation.deduplication_key == deduplication_key)
    )
    if existing is not None:
        _require_matching_replay(
            existing,
            observed_at=observed_at,
            valid_from=valid_from,
            valid_to=valid_to,
            value=normalized_value,
            value_type=value_type,
            evidence=evidence,
            source_locator=source_locator,
        )
        return existing, False

    observation = EntityTimeSeriesObservation(
        tenant_id=entity.tenant_id,
        project_id=entity.project_id,
        project_branch_id=owner_of(entity, session),
        entity_id=entity.id,
        property_name=property_name,
        observed_at=observed_at,
        valid_from=valid_from,
        valid_to=valid_to,
        value=normalized_value,
        value_type=value_type,
        deduplication_key=deduplication_key,
        evidence=evidence,
        source_locator=source_locator,
        actor_id=actor_id,
    )
    try:
        with session.begin_nested():
            session.add(observation)
            session.flush()
        return observation, True
    except IntegrityError:
        replay = session.scalar(
            select(EntityTimeSeriesObservation)
            .where(EntityTimeSeriesObservation.entity_id == entity.id)
            .where(EntityTimeSeriesObservation.property_name == property_name)
            .where(EntityTimeSeriesObservation.deduplication_key == deduplication_key)
        )
        if replay is None:
            raise
        _require_matching_replay(
            replay,
            observed_at=observed_at,
            valid_from=valid_from,
            valid_to=valid_to,
            value=normalized_value,
            value_type=value_type,
            evidence=evidence,
            source_locator=source_locator,
        )
        return replay, False


def direct_observation_value_type(
    session: Session,
    *,
    entity_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_name: str,
    owners: Mapping[uuid.UUID, set[uuid.UUID]],
) -> str | None:
    """Read the property's type without hydrating its observation history.

    ``owners`` is ``source_owners`` for ``entity_id`` in its project and tenant.
    """

    from backend.modules.ontology.timeseries.direct_access import (
        admitted_direct_owners,
        assert_direct_current,
    )

    owners = admitted_direct_owners(
        session, owners=owners, property_name=property_name, operation="aggregate"
    )
    if not owners:
        return None
    statement = (
        select(EntityTimeSeriesObservation.value_type)
        .where(col(EntityTimeSeriesObservation.entity_id).in_(tuple(owners)))
        .where(col(EntityTimeSeriesObservation.property_name) == property_name)
        .order_by(col(EntityTimeSeriesObservation.id))
        .limit(1)
    )
    if tenant_id is not None:
        statement = statement.where(col(EntityTimeSeriesObservation.tenant_id) == tenant_id)
    result = session.scalar(statement)
    assert_direct_current(session, {(source, property_name) for source in owners}, "aggregate")
    return result


def list_direct_observation_points(
    session: Session,
    *,
    entity_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_name: str,
    start: datetime,
    end: datetime,
    value_type: str,
    granularity: str,
    limit: int,
    owners: Mapping[uuid.UUID, set[uuid.UUID]] | None = None,
) -> list[dict[str, Any]]:
    """Bucket sparse observations in SQL, returning at most ``limit + 1`` rows."""

    if granularity not in {"minute", "hour", "day", "month", "year"}:
        raise ValueError(f"unsupported bucket granularity: {granularity!r}")
    lower = _aware_utc(start)
    upper = _aware_utc(end)
    effective = func.coalesce(
        col(EntityTimeSeriesObservation.valid_from),
        col(EntityTimeSeriesObservation.observed_at),
    )
    bucket = func.date_trunc(granularity, effective).label("bucket")
    interval_conditions = and_(
        col(EntityTimeSeriesObservation.valid_from).is_not(None),
        or_(
            col(EntityTimeSeriesObservation.valid_to).is_(None),
            col(EntityTimeSeriesObservation.valid_to) >= lower,
        ),
        col(EntityTimeSeriesObservation.valid_from) <= upper,
    )
    point_conditions = and_(
        col(EntityTimeSeriesObservation.valid_from).is_(None),
        col(EntityTimeSeriesObservation.observed_at) >= lower,
        col(EntityTimeSeriesObservation.observed_at) <= upper,
    )
    scope = or_(interval_conditions, point_conditions)
    if owners is None:
        owners = source_owners(session, entity_ids=[entity_id], tenant_id=tenant_id)
    from backend.modules.ontology.timeseries.direct_access import (
        admitted_direct_owners,
        assert_direct_current,
    )

    owners = admitted_direct_owners(
        session, owners=owners, property_name=property_name, operation="aggregate"
    )
    if not owners:
        return []
    admitted_pairs = {(source, property_name) for source in owners}
    common: tuple[Any, ...] = (
        col(EntityTimeSeriesObservation.entity_id).in_(tuple(owners)),
        col(EntityTimeSeriesObservation.property_name) == property_name,
        scope,
    )
    if tenant_id is not None:
        common += (col(EntityTimeSeriesObservation.tenant_id) == tenant_id,)

    if value_type == "number":
        numeric_text = func.nullif(cast(col(EntityTimeSeriesObservation.value), Text), "null")
        numeric = cast(numeric_text, Float)
        statement = (
            select(bucket, func.avg(numeric).label("value"))
            .where(*common)
            .group_by(bucket)
            .order_by(bucket)
            .limit(limit + 1)
        )
        points = [{"timestamp": row[0], "value": row[1]} for row in session.exec(statement).all()]
        assert_direct_current(session, admitted_pairs, "aggregate")
        return points

    ranked_columns: tuple[Any, ...] = (
        bucket,
        typing_cast(Any, col(EntityTimeSeriesObservation.value)),
        typing_cast(Any, col(EntityTimeSeriesObservation.observed_at)),
        typing_cast(Any, col(EntityTimeSeriesObservation.valid_from)),
        typing_cast(Any, col(EntityTimeSeriesObservation.valid_to)),
        func.row_number()
        .over(
            partition_by=bucket,
            order_by=(
                (cast(col(EntityTimeSeriesObservation.value), Text) != "null").desc(),
                effective.desc(),
                col(EntityTimeSeriesObservation.id).desc(),
            ),
        )
        .label("bucket_rank"),
    )
    select_any: Any = select
    ranked = select_any(*ranked_columns).where(*common).subquery("ranked_observations")
    statement = (
        select_any(
            ranked.c.bucket,
            ranked.c.value,
            ranked.c.observed_at,
            ranked.c.valid_from,
            ranked.c.valid_to,
        )
        .where(ranked.c.bucket_rank == 1)
        .order_by(ranked.c.bucket)
        .limit(limit + 1)
    )
    points = [
        {
            "timestamp": row[0],
            "value": row[1],
            "observed_at": row[2],
            "valid_from": row[3],
            "valid_to": row[4],
        }
        for row in session.exec(statement).all()
    ]
    assert_direct_current(session, admitted_pairs, "aggregate")
    return points


def _require_consistent_value_type(
    session: Session,
    *,
    entity: Entity,
    property_name: str,
    value_type: str,
    value_type_cache: dict[tuple[uuid.UUID, str], str] | None = None,
) -> None:
    cache_key = (entity.id, property_name)
    if value_type_cache is not None and cache_key in value_type_cache:
        cached_type = value_type_cache[cache_key]
        if cached_type != value_type:
            raise ValueError(f"property {property_name!r} already uses value_type {cached_type!r}")
        return
    direct_type: str | None = session.scalar(
        select(EntityTimeSeriesObservation.value_type)
        .where(EntityTimeSeriesObservation.entity_id == entity.id)
        .where(EntityTimeSeriesObservation.property_name == property_name)
        .limit(1)
    )
    ref_type = next(
        (
            ref.value_type
            for ref in list_entity_timeseries_refs(
                session,
                entity_ids=[entity.id],
                project_id=entity.project_id,
                tenant_id=entity.tenant_id,
                property_names=[property_name],
            ).get(entity.id, [])
            if ref.property_name == property_name
        ),
        None,
    )
    resolved_type = direct_type or ref_type
    if value_type_cache is not None:
        value_type_cache[cache_key] = resolved_type or value_type
    if resolved_type is not None and resolved_type != value_type:
        raise ValueError(f"property {property_name!r} already uses value_type {resolved_type!r}")


def normalize_observation_value(value: Any, value_type: str) -> Any:
    """``value`` as stored for ``value_type``; raises ``ValueError`` on a mismatch."""

    if value is None:
        return None
    if value_type == "string":
        if not isinstance(value, str):
            raise ValueError("string observations require a string value")
        return value
    if value_type == "boolean":
        if not isinstance(value, bool):
            raise ValueError("boolean observations require a boolean value")
        return value
    if value_type == "number":
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError("number observations require a numeric value")
        if not math.isfinite(float(value)):
            raise ValueError("number observations require a finite value")
        return value
    if isinstance(value, datetime):
        return _aware_utc(value).isoformat()
    if not isinstance(value, str):
        raise ValueError("datetime observations require an ISO datetime string")
    try:
        return _aware_utc(datetime.fromisoformat(value.replace("Z", "+00:00"))).isoformat()
    except ValueError as exc:
        raise ValueError("datetime observations require an ISO datetime string") from exc


def _require_matching_replay(
    existing: EntityTimeSeriesObservation,
    *,
    observed_at: datetime,
    valid_from: datetime | None,
    valid_to: datetime | None,
    value: Any,
    value_type: str,
    evidence: str,
    source_locator: dict[str, Any] | None,
) -> None:
    existing_times = (
        _aware_utc(existing.observed_at),
        _aware_utc(existing.valid_from) if existing.valid_from is not None else None,
        _aware_utc(existing.valid_to) if existing.valid_to is not None else None,
    )
    if existing_times != (observed_at, valid_from, valid_to) or (
        existing.value,
        existing.value_type,
        existing.evidence,
        existing.source_locator,
    ) != (value, value_type, evidence, source_locator):
        raise ValueError("idempotency_key already belongs to a different observation")


def _deduplication_key(
    *,
    idempotency_key: str | None,
    observed_at: datetime,
    valid_from: datetime | None,
    valid_to: datetime | None,
    value: Any,
    evidence: str,
    source_locator: dict[str, Any] | None,
) -> str:
    if idempotency_key is not None:
        clean = idempotency_key.strip()
        if not clean:
            raise ValueError("idempotency_key must not be blank")
        return hashlib.sha256(clean.encode()).hexdigest()
    payload = {
        "observed_at": observed_at.isoformat(),
        "valid_from": valid_from.isoformat() if valid_from is not None else None,
        "valid_to": valid_to.isoformat() if valid_to is not None else None,
        "value": value,
        "evidence": evidence,
        "source_locator": source_locator,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


__all__ = [
    "direct_observation_value_type",
    "insert_entity_timeseries_observation",
    "list_direct_observation_points",
    "list_direct_observations",
    "normalize_observation_value",
]
