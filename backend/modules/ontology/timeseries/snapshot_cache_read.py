"""Read validated scalar snapshots from packed Postgres time-series arrays."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import DateTime, Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlmodel import Session

from backend.core.db.row_security_joins import row_security_join
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.timeseries.cache_freshness import cache_freshness_sql
from backend.modules.ontology.timeseries.cache_read import (
    cache_source_key,
    cache_source_key_parts,
)

_DATATABLE_JOIN = row_security_join(
    "data_tables", "datatable", "legacy.datatable_id, source.datatable_id"
)


@dataclass(frozen=True)
class CachedSnapshot:
    ref_id: uuid.UUID
    entity_id: uuid.UUID
    property_name: str
    value_type: str
    value: Any
    observed_at: datetime | None
    first_observed_at: datetime | None
    last_observed_at: datetime | None


def load_cached_snapshots(
    session: Session,
    *,
    refs: list[EntityTimeSeriesPropertyRef],
    as_of: datetime,
) -> dict[uuid.UUID, CachedSnapshot]:
    """Return exact fresh cache hits without transferring complete histories."""
    if not refs:
        return {}
    requested = {ref.id: ref for ref in refs}
    # Cache construction sorts dated observations ascending and puts undated
    # observations last. For the overwhelmingly common current/future
    # snapshot, the last dated cell is therefore the answer and the lateral
    # array walk is not executed. Historical reads retain the bounded walk to
    # find their predecessor.
    statement = text(
        f"""
        SELECT cache.id, cache.ref_id, cache.entity_id, cache.mapping_id,
               cache.property_name, cache.value_type,
               cache.updated_at AS cached_at,
               source.tenant_id AS source_tenant_id,
               source.project_id AS source_project_id,
               source.project_branch_id AS source_project_branch_id,
               source.datatable_id AS source_datatable_id,
               source.identity_filter AS source_identity_filter,
               definition.timestamp_column AS source_timestamp_column,
               definition.value_column AS source_value_column,
               (cache.observed_at)[1] AS first_observed_at,
               (cache.observed_at)[tail.position] AS last_observed_at,
               (cache.observed_at)[selected.position] AS observed_at,
               CASE cache.value_type
                 WHEN 'number' THEN to_jsonb((cache.value_number)[selected.position])
                 WHEN 'string' THEN to_jsonb((cache.value_string)[selected.position])
                 WHEN 'boolean' THEN to_jsonb((cache.value_boolean)[selected.position])
                 WHEN 'datetime' THEN to_jsonb((cache.value_datetime)[selected.position])
               END AS value
          FROM entity_timeseries_cache cache
          LEFT JOIN entity_timeseries_property_refs legacy ON cache.ref_id = legacy.id
          LEFT JOIN entity_timeseries_source_refs source ON cache.source_ref_id = source.id
          LEFT JOIN entity_timeseries_property_definitions definition
            ON definition.mapping_id = source.mapping_id
           AND {
            same_scope_sql(
                "definition.project_branch_id",
                "source.project_branch_id",
                left_table="entity_timeseries_property_definitions",
                right_table="entity_timeseries_source_refs",
            )
        }
           AND definition.definition_fingerprint = source.definition_fingerprint
           AND definition.property_name = cache.property_name
          {_DATATABLE_JOIN}
          CROSS JOIN LATERAL (
            SELECT cardinality(array_remove(cache.observed_at, NULL)) AS position
          ) tail
          LEFT JOIN LATERAL (
            SELECT observations.position
              FROM unnest(cache.observed_at) WITH ORDINALITY
                AS observations(stamp, position)
             WHERE observations.stamp <= :as_of
             ORDER BY observations.position DESC
             LIMIT 1
          ) point
            ON (cache.observed_at)[tail.position] > :as_of
          CROSS JOIN LATERAL (
            SELECT CASE
              WHEN (cache.observed_at)[tail.position] <= :as_of THEN tail.position
              ELSE point.position
            END AS position
          ) selected
         WHERE cache.entity_id = ANY(CAST(:entity_ids AS uuid[]))
           AND cache.property_name = ANY(CAST(:property_names AS text[]))
           AND datatable.archived_at IS NULL
           AND datatable.live_transaction_id IS NOT NULL
           AND cache.source_transaction_id = datatable.live_transaction_id
           AND cache.tenant_id IS NOT DISTINCT FROM datatable.tenant_id
           AND CASE cache.value_type
                 WHEN 'number' THEN cardinality(cache.value_number)
                 WHEN 'string' THEN cardinality(cache.value_string)
                 WHEN 'boolean' THEN cardinality(cache.value_boolean)
                 WHEN 'datetime' THEN cardinality(cache.value_datetime)
               END = cardinality(cache.observed_at)
           AND (
             (cache.updated_at >= legacy.updated_at
              AND cache.entity_id = legacy.entity_id
              AND cache.mapping_id = legacy.mapping_id
              AND cache.property_name = legacy.property_name
              AND cache.value_type = legacy.value_type
              AND legacy.project_id = datatable.project_id
              AND legacy.tenant_id IS NOT DISTINCT FROM datatable.tenant_id)
             OR
             ({cache_freshness_sql("cache", "source")}
              AND cache.entity_id = source.entity_id
              AND cache.mapping_id = source.mapping_id
              AND source.project_id = datatable.project_id
              AND source.tenant_id IS NOT DISTINCT FROM datatable.tenant_id)
           )
        """
    ).bindparams(
        bindparam("entity_ids", type_=ARRAY(UUID(as_uuid=True))),
        bindparam("property_names", type_=ARRAY(Text())),
        bindparam("as_of", type_=DateTime(timezone=False)),
    )
    snapshots: dict[uuid.UUID, CachedSnapshot] = {}
    equivalents: dict[tuple[Any, ...], tuple[datetime, CachedSnapshot]] = {}
    rows = session.execute(
        statement,
        {
            "entity_ids": list(dict.fromkeys(ref.entity_id for ref in refs)),
            "property_names": list(dict.fromkeys(ref.property_name for ref in refs)),
            "as_of": _naive_utc(as_of),
        },
    )
    for row in rows:
        key = row.ref_id if row.ref_id is not None else row.id
        value = row.value
        if value is not None and row.value_type == "datetime" and isinstance(value, str):
            value = datetime.fromisoformat(value)
        candidate = CachedSnapshot(
            ref_id=key,
            entity_id=row.entity_id,
            property_name=row.property_name,
            value_type=row.value_type,
            value=value,
            observed_at=row.observed_at,
            first_observed_at=row.first_observed_at,
            last_observed_at=row.last_observed_at,
        )
        ref = requested.get(key)
        if ref is not None and (
            row.entity_id,
            row.mapping_id,
            row.property_name,
            row.value_type,
        ) == (ref.entity_id, ref.mapping_id, ref.property_name, ref.value_type):
            snapshots[key] = candidate
        if row.source_project_id is not None and row.source_timestamp_column is not None:
            source_key = cache_source_key_parts(
                tenant_id=row.source_tenant_id,
                project_id=row.source_project_id,
                project_branch_id=row.source_project_branch_id,
                datatable_id=row.source_datatable_id,
                property_name=row.property_name,
                timestamp_column=row.source_timestamp_column,
                value_column=row.source_value_column,
                value_type=row.value_type,
                identity_filter=row.source_identity_filter or {},
            )
            previous = equivalents.get(source_key)
            if previous is None or row.cached_at > previous[0]:
                equivalents[source_key] = (row.cached_at, candidate)
    for ref in refs:
        if ref.id in snapshots:
            continue
        equivalent = equivalents.get(cache_source_key(ref))
        if equivalent is not None and _naive_utc(equivalent[0]) >= _naive_utc(ref.updated_at):
            snapshots[ref.id] = replace(equivalent[1], ref_id=ref.id)
    return snapshots


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
