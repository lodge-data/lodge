"""Aggregate bounded packed time-series cache rows inside Postgres."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime, timezone
from typing import Any

from sqlalchemy import DateTime, Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlmodel import Session

from backend.core.db.row_security_joins import row_security_join
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.timeseries.cache_freshness import cache_freshness_sql
from backend.modules.ontology.timeseries.cache_read import cache_source_key
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest

_DATATABLE_JOIN = row_security_join(
    "data_tables", "datatable", "legacy.datatable_id, source.datatable_id"
)


def summarize_cached_series(
    session: Session,
    *,
    refs_by_owner: dict[uuid.UUID, list[EntityTimeSeriesPropertyRef]],
    request: HistorySummaryRequest,
) -> dict[uuid.UUID, list[dict[str, Any]]] | None:
    """Return complete summaries, or ``None`` when any requested ref misses cache.

    Alignment, deterministic coincident-source selection, grouping, and numeric
    aggregation happen in Postgres. A miss preserves the source-scan fallback;
    this remains an accelerator rather than a second source of truth.
    """
    from backend.modules.ontology.timeseries.source_ref_access import (
        admitted_property_refs,
        assert_refs_current,
    )

    original_refs = refs_by_owner
    projects = {ref.project_id for refs in refs_by_owner.values() for ref in refs}
    if len(projects) > 1:
        raise ValueError("A time-series summary cannot cross projects.")
    if projects:
        refs_by_owner = admitted_property_refs(
            session,
            project_id=next(iter(projects)),
            refs_by_owner=refs_by_owner,
            operation="aggregate",
        )
    unique: dict[tuple[uuid.UUID, tuple[Any, ...]], EntityTimeSeriesPropertyRef] = {}
    for owner_id, refs in refs_by_owner.items():
        for ref in refs:
            key = (owner_id, cache_source_key(ref))
            previous = unique.get(key)
            if previous is None or str(ref.id) < str(previous.id):
                unique[key] = ref
    requested = [(owner_id, ref) for (owner_id, _key), ref in unique.items()]
    if not requested:
        return {owner_id: [] for owner_id in refs_by_owner}
    windows = list(request.windows)
    rows = session.execute(
        _SUMMARY_QUERY,
        {
            "owner_ids": [owner_id for owner_id, _ref in requested],
            "ref_ids": [ref.id for _owner_id, ref in requested],
            "source_entity_ids": [ref.entity_id for _owner_id, ref in requested],
            "mapping_ids": [ref.mapping_id for _owner_id, ref in requested],
            "property_names": [ref.property_name for _owner_id, ref in requested],
            "value_types": [ref.value_type for _owner_id, ref in requested],
            "ref_updated_at": [_naive_utc(ref.updated_at) for _owner_id, ref in requested],
            "tenant_ids": [ref.tenant_id for _owner_id, ref in requested],
            "project_ids": [ref.project_id for _owner_id, ref in requested],
            "branch_ids": [ref.project_branch_id for _owner_id, ref in requested],
            "datatable_ids": [ref.datatable_id for _owner_id, ref in requested],
            "timestamp_columns": [ref.timestamp_column for _owner_id, ref in requested],
            "value_columns": [ref.value_column for _owner_id, ref in requested],
            "identity_filter_keys": [ref.identity_filter_key or "" for _owner_id, ref in requested],
            "anchor_property": request.anchor_property,
            "group_names": request.group_by,
            "timestamp_mode": request.timestamp_mode,
            "include_source_refs": request.include_source_refs,
            "window_keys": [window.key for window in windows] or [""],
            "window_starts": [_naive_utc(window.start) for window in windows]
            or [_naive_utc(request.start)],
            "window_ends": [_naive_utc(window.end) for window in windows]
            or [_naive_utc(request.end)],
        },
    ).one()
    if rows.matched_count != rows.requested_count:
        return None
    summaries: dict[uuid.UUID, list[dict[str, Any]]] = {owner_id: [] for owner_id in refs_by_owner}
    for raw in rows.summaries or []:
        owner_id = uuid.UUID(str(raw["owner_id"]))
        values = raw["values"]
        for stats in values.values():
            numbers = stats.pop("numbers")
            if numbers:
                try:
                    total = math.fsum(numbers)
                except OverflowError as exc:
                    raise ValueError("Numeric summary exceeds the finite number range.") from exc
                if not math.isfinite(total):
                    raise ValueError("Numeric summary exceeds the finite number range.")
                stats["sum"] = total
                stats["mean"] = total / len(numbers)
        summaries.setdefault(owner_id, []).append(
            {
                **({"window": raw["window"]} if raw.get("window") is not None else {}),
                "group": raw["group_values"],
                "observation_count": raw["observation_count"],
                "timestamps": [_iso_utc(stamp) for stamp in raw["timestamps"]],
                "values": values,
            }
        )
    if projects:
        assert_refs_current(
            session,
            project_id=next(iter(projects)),
            original=original_refs,
            admitted=refs_by_owner,
            operation="aggregate",
        )
    return summaries


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _iso_utc(value: datetime | str) -> str:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    aware = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    return aware.isoformat()


_SUMMARY_QUERY = text(
    f"""
    WITH windows AS MATERIALIZED (
      SELECT * FROM unnest(
        CAST(:window_keys AS text[]), CAST(:window_starts AS timestamp[]),
        CAST(:window_ends AS timestamp[])
      ) AS requested(window_key, window_start, window_end)
    ), requested AS MATERIALIZED (
      SELECT *
        FROM unnest(
          CAST(:owner_ids AS uuid[]), CAST(:ref_ids AS uuid[]),
          CAST(:source_entity_ids AS uuid[]), CAST(:mapping_ids AS uuid[]),
          CAST(:property_names AS text[]), CAST(:value_types AS text[]),
          CAST(:ref_updated_at AS timestamp[]), CAST(:tenant_ids AS uuid[]),
          CAST(:project_ids AS uuid[]), CAST(:branch_ids AS uuid[]),
          CAST(:datatable_ids AS uuid[]), CAST(:timestamp_columns AS text[]),
          CAST(:value_columns AS text[]), CAST(:identity_filter_keys AS text[])
        ) AS wanted(owner_id, ref_id, source_entity_id, mapping_id,
                    property_name, value_type, ref_updated_at, tenant_id,
                    project_id, branch_id, datatable_id, timestamp_column,
                    value_column, identity_filter_key)
    ), matched AS MATERIALIZED (
      SELECT * FROM (
        SELECT wanted.*, cache.id AS cache_id, cache.ref_id AS cache_ref_id,
               cache.observed_at, cache.value_number, cache.value_string,
               cache.value_boolean, cache.value_datetime,
               row_number() OVER (
                 PARTITION BY wanted.owner_id, wanted.ref_id
                 ORDER BY CASE WHEN cache.ref_id = wanted.ref_id OR cache.id = wanted.ref_id
                               THEN 0 ELSE 1 END,
                          cache.updated_at DESC
               ) AS match_rank
          FROM requested wanted
          JOIN entity_timeseries_cache cache
            ON cache.entity_id = wanted.source_entity_id
           AND cache.property_name = wanted.property_name
           AND cache.value_type = wanted.value_type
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
         WHERE (source.id IS NOT NULL OR cache.updated_at >= wanted.ref_updated_at)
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
           AND NOT EXISTS (
             SELECT 1 FROM generate_subscripts(cache.observed_at, 1) position
              WHERE position > 1
                AND cache.observed_at[position - 1] > cache.observed_at[position]
           )
           AND (
             cache.ref_id = wanted.ref_id OR cache.id = wanted.ref_id OR (
               source.tenant_id IS NOT DISTINCT FROM wanted.tenant_id
               AND source.project_id = wanted.project_id
               AND {
        same_scope_sql(
            "source.project_branch_id",
            "wanted.branch_id",
            left_table="entity_timeseries_source_refs",
        )
    }
               AND source.datatable_id = wanted.datatable_id
               AND source.identity_filter_key = wanted.identity_filter_key
               AND definition.timestamp_column = wanted.timestamp_column
               AND definition.value_column = wanted.value_column
               AND definition.value_type = wanted.value_type
             )
           )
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
      ) candidates
      WHERE candidates.match_rank = 1
    ), points AS MATERIALIZED (
      SELECT matched.owner_id, windows.window_key, matched.ref_id, matched.property_name,
             matched.observed_at[position] AS stamp,
             CASE matched.value_type
               WHEN 'number' THEN CASE
                 WHEN matched.value_number[position] = 'NaN'::double precision
                   OR matched.value_number[position] = 'Infinity'::double precision
                   OR matched.value_number[position] = '-Infinity'::double precision
                 THEN 'null'::jsonb
                 ELSE to_jsonb(matched.value_number[position])
               END
               WHEN 'string' THEN to_jsonb(matched.value_string[position])
               WHEN 'boolean' THEN to_jsonb(matched.value_boolean[position])
               WHEN 'datetime' THEN to_jsonb(matched.value_datetime[position])
             END AS value,
             row_number() OVER (
               PARTITION BY matched.owner_id, windows.window_key, matched.property_name,
                            matched.observed_at[position]
               ORDER BY matched.ref_id, position
             ) AS source_rank
        FROM matched
        CROSS JOIN LATERAL generate_subscripts(matched.observed_at, 1) position
        JOIN windows ON matched.observed_at[position] >= windows.window_start
                    AND matched.observed_at[position] <= windows.window_end
    ), aligned AS MATERIALIZED (
      SELECT owner_id, window_key, stamp,
             jsonb_object_agg(property_name, value) AS values,
             jsonb_object_agg(property_name, to_jsonb(ref_id::text)) AS sources
        FROM points
       WHERE source_rank = 1
       GROUP BY owner_id, window_key, stamp
    ), anchored AS MATERIALIZED (
      SELECT aligned.*,
             COALESCE((
               SELECT jsonb_object_agg(group_name, aligned.values -> group_name)
                 FROM unnest(CAST(:group_names AS text[])) group_name
             ), '{{}}'::jsonb) AS group_values
        FROM aligned
       WHERE aligned.values ? :anchor_property
         AND aligned.values -> :anchor_property <> 'null'::jsonb
    ), properties AS (
      SELECT DISTINCT property_name FROM requested
    ), property_stats AS MATERIALIZED (
      SELECT anchored.owner_id, anchored.window_key, anchored.group_values,
             properties.property_name,
             count(*) FILTER (
               WHERE anchored.values ? properties.property_name
                 AND anchored.values -> properties.property_name <> 'null'::jsonb
             ) AS value_count,
             count(*) FILTER (
               WHERE jsonb_typeof(anchored.values -> properties.property_name) = 'number'
             ) AS numeric_count,
             sum((anchored.values ->> properties.property_name)::numeric) FILTER (
               WHERE jsonb_typeof(anchored.values -> properties.property_name) = 'number'
             ) AS numeric_sum,
             min((anchored.values ->> properties.property_name)::numeric) FILTER (
               WHERE jsonb_typeof(anchored.values -> properties.property_name) = 'number'
             ) AS numeric_min,
             max((anchored.values ->> properties.property_name)::numeric) FILTER (
               WHERE jsonb_typeof(anchored.values -> properties.property_name) = 'number'
             ) AS numeric_max,
             array_agg((anchored.values ->> properties.property_name)::double precision
                       ORDER BY anchored.stamp) FILTER (
               WHERE jsonb_typeof(anchored.values -> properties.property_name) = 'number'
             ) AS numeric_values,
             (array_agg(anchored.values -> properties.property_name ORDER BY anchored.stamp)
               FILTER (WHERE anchored.values ? properties.property_name
                         AND anchored.values -> properties.property_name <> 'null'::jsonb))[1]
               AS first_value,
             (array_agg(anchored.values -> properties.property_name ORDER BY anchored.stamp DESC)
               FILTER (WHERE anchored.values ? properties.property_name
                         AND anchored.values -> properties.property_name <> 'null'::jsonb))[1]
               AS last_value,
             CASE WHEN CAST(:include_source_refs AS boolean) THEN
               array_agg(DISTINCT anchored.sources ->> properties.property_name
                         ORDER BY anchored.sources ->> properties.property_name)
                 FILTER (WHERE anchored.sources ? properties.property_name
                           AND anchored.values ? properties.property_name
                           AND anchored.values -> properties.property_name <> 'null'::jsonb)
             ELSE ARRAY[]::text[] END AS source_ref_ids
        FROM anchored CROSS JOIN properties
       GROUP BY anchored.owner_id, anchored.window_key, anchored.group_values,
                properties.property_name
    ), value_objects AS MATERIALIZED (
      SELECT owner_id, window_key, group_values,
             jsonb_object_agg(property_name, jsonb_build_object(
               'count', value_count,
               'numeric_count', numeric_count,
               'sum', numeric_sum,
               'mean', CASE WHEN numeric_count > 0 THEN numeric_sum / numeric_count ELSE NULL END,
               'numbers', COALESCE(to_jsonb(numeric_values), '[]'::jsonb),
               'min', numeric_min, 'max', numeric_max,
               'first', first_value, 'last', last_value,
               'source_ref_ids', COALESCE(to_jsonb(source_ref_ids), '[]'::jsonb)
             )) AS values
        FROM property_stats
       GROUP BY owner_id, window_key, group_values
    ), summary_rows AS (
      SELECT anchored.owner_id, anchored.window_key, anchored.group_values,
             count(*) AS observation_count,
             min(anchored.stamp) AS first_stamp,
             CASE CAST(:timestamp_mode AS text)
               WHEN 'none' THEN ARRAY[]::timestamp[]
               WHEN 'bounds' THEN CASE
                 WHEN min(anchored.stamp) = max(anchored.stamp)
                   THEN ARRAY[min(anchored.stamp)]
                 ELSE ARRAY[min(anchored.stamp), max(anchored.stamp)]
               END
               ELSE array_agg(anchored.stamp ORDER BY anchored.stamp)
             END AS timestamps,
             value_objects.values
        FROM anchored
        JOIN value_objects USING (owner_id, window_key, group_values)
       GROUP BY anchored.owner_id, anchored.window_key, anchored.group_values, value_objects.values
    ), counts AS (
      SELECT (SELECT count(*) FROM requested) AS requested_count,
             (SELECT count(*) FROM matched) AS matched_count
    )
    SELECT counts.requested_count, counts.matched_count,
           COALESCE(jsonb_agg(jsonb_build_object(
             'owner_id', summary_rows.owner_id,
             'window', NULLIF(summary_rows.window_key, ''),
             'group_values', summary_rows.group_values,
             'observation_count', summary_rows.observation_count,
             'timestamps', summary_rows.timestamps,
             'values', summary_rows.values
           ) ORDER BY summary_rows.owner_id, summary_rows.window_key, summary_rows.first_stamp)
           FILTER (WHERE summary_rows.owner_id IS NOT NULL), '[]'::jsonb) AS summaries
      FROM counts LEFT JOIN summary_rows ON TRUE
     GROUP BY counts.requested_count, counts.matched_count
    """
).bindparams(
    bindparam("owner_ids", type_=ARRAY(UUID(as_uuid=True))),
    bindparam("ref_ids", type_=ARRAY(UUID(as_uuid=True))),
    bindparam("source_entity_ids", type_=ARRAY(UUID(as_uuid=True))),
    bindparam("mapping_ids", type_=ARRAY(UUID(as_uuid=True))),
    bindparam("property_names", type_=ARRAY(Text())),
    bindparam("value_types", type_=ARRAY(Text())),
    bindparam("ref_updated_at", type_=ARRAY(DateTime(timezone=False))),
    bindparam("tenant_ids", type_=ARRAY(UUID(as_uuid=True))),
    bindparam("project_ids", type_=ARRAY(UUID(as_uuid=True))),
    bindparam("branch_ids", type_=ARRAY(UUID(as_uuid=True))),
    bindparam("datatable_ids", type_=ARRAY(UUID(as_uuid=True))),
    bindparam("timestamp_columns", type_=ARRAY(Text())),
    bindparam("value_columns", type_=ARRAY(Text())),
    bindparam("identity_filter_keys", type_=ARRAY(Text())),
    bindparam("window_keys", type_=ARRAY(Text())),
    bindparam("window_starts", type_=ARRAY(DateTime(timezone=False))),
    bindparam("window_ends", type_=ARRAY(DateTime(timezone=False))),
    bindparam("anchor_property", type_=Text()),
    bindparam("group_names", type_=ARRAY(Text())),
)


__all__ = ["summarize_cached_series"]
