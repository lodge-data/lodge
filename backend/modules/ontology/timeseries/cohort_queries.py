"""SQL plans used by normalized time-series cohort reads."""

from __future__ import annotations

from datetime import timezone
from typing import Any, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    main_owned_sql,
    same_scope_sql,
)
from backend.modules.ontology.timeseries.cache_freshness import cache_freshness_sql


def query_cohort_rows(
    session: Session,
    *,
    query: Any,
    sources: Sequence[Any],
    project_id: Any,
    tenant_id: Any,
    property_names: Sequence[str],
    request: Any,
    denied_source_fields: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Execute one bounded cohort aggregate chunk."""
    start = request.start
    end = request.end
    if start.tzinfo is not None:
        start = start.astimezone(timezone.utc).replace(tzinfo=None)
    if end.tzinfo is not None:
        end = end.astimezone(timezone.utc).replace(tzinfo=None)
    windows = list(request.windows)
    window_keys = [window.key for window in windows] or [""]
    window_starts = [
        window.start.astimezone(timezone.utc).replace(tzinfo=None)
        if window.start.tzinfo is not None
        else window.start
        for window in windows
    ] or [start]
    window_ends = [
        window.end.astimezone(timezone.utc).replace(tzinfo=None)
        if window.end.tzinfo is not None
        else window.end
        for window in windows
    ] or [end]
    return list(
        session.execute(
            query,
            {
                "source_ref_ids": [source.source_ref_id for source in sources],
                "owner_ids": [source.owner_id for source in sources],
                "property_names": list(dict.fromkeys(property_names)),
                "denied_source_fields": denied_source_fields,
                "anchor_property": request.anchor_property,
                "group_names": request.group_by,
                "start": start,
                "end": end,
                "timestamp_mode": request.timestamp_mode,
                "include_source_refs": request.include_source_refs,
                "window_keys": window_keys,
                "window_starts": window_starts,
                "window_ends": window_ends,
                "project_id": project_id,
                "tenant_id": tenant_id,
            },
        )
        .scalars()
        .one()
        or []
    )


UNIQUE_SOURCE_COHORT_SUMMARY_QUERY = text(
    f"""
    WITH windows AS MATERIALIZED (
      SELECT * FROM unnest(
        CAST(:window_keys AS text[]), CAST(:window_starts AS timestamp[]),
        CAST(:window_ends AS timestamp[])
      ) AS requested(window_key, window_start, window_end)
    ), span AS MATERIALIZED (
      SELECT min(window_start) AS lo, max(window_end) AS hi FROM windows
    ), selected AS MATERIALIZED (
      SELECT * FROM unnest(CAST(:source_ref_ids AS uuid[]), CAST(:owner_ids AS uuid[]))
        AS chosen(source_ref_id, owner_id)
    ), points AS MATERIALIZED (
      SELECT selected.owner_id, windows.window_key, cache.source_ref_id, cache.property_name,
             cache.value_type, cache.observed_at[position] AS stamp,
             CASE WHEN cache.value_type = 'number'
                    AND cache.value_number[position] NOT IN (
                      'NaN'::double precision, 'Infinity'::double precision,
                      '-Infinity'::double precision
                    )
                  THEN cache.value_number[position] END AS number_value,
             CASE WHEN cache.value_type = 'string'
                  THEN cache.value_string[position] END AS string_value,
             CASE WHEN cache.value_type = 'boolean'
                  THEN cache.value_boolean[position] END AS boolean_value,
             CASE WHEN cache.value_type = 'datetime'
                  THEN cache.value_datetime[position] END AS datetime_value
      FROM selected
      JOIN entity_timeseries_source_refs source ON source.id = selected.source_ref_id
      JOIN data_tables datatable ON datatable.id = source.datatable_id
      JOIN entity_timeseries_cache cache ON cache.source_ref_id = selected.source_ref_id
      CROSS JOIN span
      CROSS JOIN LATERAL generate_subscripts(cache.observed_at, 1) position
      JOIN windows ON cache.observed_at[position] >= windows.window_start
                  AND cache.observed_at[position] <= windows.window_end
      WHERE source.project_id = :project_id
        AND source.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
        AND datatable.archived_at IS NULL
        AND datatable.live_transaction_id IS NOT NULL
        AND cache.source_transaction_id = datatable.live_transaction_id
        AND {cache_freshness_sql("cache", "source")}
        AND cache.property_name = ANY(CAST(:property_names AS text[]))
        AND (CAST(:denied_source_fields AS text[]) IS NULL OR
             (cache.source_ref_id::text || '/' || cache.property_name)
             <> ALL(CAST(:denied_source_fields AS text[])))
        -- Drop a packed row whose WHOLE dated span misses every window before
        -- the lateral expands it. Without this the join unnests each row once
        -- per window and throws the surplus away afterwards: measured against
        -- production, a 2,000-source cohort over three seasons expanded 48,028
        -- rows into 144,084 and discarded 123,558 of them, and because the
        -- packed columns are TOASTed arrays the discarded work is READ COST --
        -- 42,762 blocks and 12.4s of the 12.8s total was I/O. Pruning first
        -- takes it to 15,632 blocks and 3.3s for byte-identical output.
        --
        -- Written as the two array expressions that
        -- ``ix_entity_timeseries_cache_property_window`` indexes, so the
        -- planner can answer it from that index rather than from the heap.
        -- Correct because cache construction sorts dated observations
        -- ascending with undated ones last, so those expressions ARE the row's
        -- first and last dated stamps; a row outside [lo, hi] cannot hold a
        -- stamp inside any individual window, and a NULL stamp never satisfies
        -- the window comparison below either way.
        AND (array_remove(cache.observed_at, NULL))[
              cardinality(array_remove(cache.observed_at, NULL))
            ] >= span.lo
        AND (array_remove(cache.observed_at, NULL))[1] <= span.hi
    ), anchored AS MATERIALIZED (
      SELECT owner_id, window_key, stamp,
             COALESCE(jsonb_object_agg(property_name, CASE value_type
               WHEN 'number' THEN to_jsonb(number_value)
               WHEN 'string' THEN to_jsonb(string_value)
               WHEN 'boolean' THEN to_jsonb(boolean_value)
               WHEN 'datetime' THEN to_jsonb(datetime_value)
             END)
               FILTER (WHERE property_name = ANY(CAST(:group_names AS text[]))),
               '{{}}'::jsonb) AS group_values
      FROM points
      GROUP BY owner_id, window_key, stamp
      HAVING bool_or(property_name = :anchor_property AND (
        number_value IS NOT NULL OR string_value IS NOT NULL
        OR boolean_value IS NOT NULL OR datetime_value IS NOT NULL
      ))
    ), property_stats AS MATERIALIZED (
      SELECT points.owner_id, points.window_key, anchored.group_values, points.property_name,
             count(*) FILTER (WHERE number_value IS NOT NULL OR string_value IS NOT NULL
               OR boolean_value IS NOT NULL OR datetime_value IS NOT NULL) AS value_count,
             count(number_value) AS numeric_count,
             sum(number_value) AS numeric_sum,
             avg(number_value) AS numeric_mean,
             min(number_value) AS minimum, max(number_value) AS maximum,
             CASE min(points.value_type)
               WHEN 'number' THEN to_jsonb((array_agg(number_value ORDER BY points.stamp)
                 FILTER (WHERE number_value IS NOT NULL))[1])
               WHEN 'string' THEN to_jsonb((array_agg(string_value ORDER BY points.stamp)
                 FILTER (WHERE string_value IS NOT NULL))[1])
               WHEN 'boolean' THEN to_jsonb((array_agg(boolean_value ORDER BY points.stamp)
                 FILTER (WHERE boolean_value IS NOT NULL))[1])
               WHEN 'datetime' THEN to_jsonb((array_agg(datetime_value ORDER BY points.stamp)
                 FILTER (WHERE datetime_value IS NOT NULL))[1])
             END AS first_value,
             CASE min(points.value_type)
               WHEN 'number' THEN to_jsonb((array_agg(number_value ORDER BY points.stamp DESC)
                 FILTER (WHERE number_value IS NOT NULL))[1])
               WHEN 'string' THEN to_jsonb((array_agg(string_value ORDER BY points.stamp DESC)
                 FILTER (WHERE string_value IS NOT NULL))[1])
               WHEN 'boolean' THEN to_jsonb((array_agg(boolean_value ORDER BY points.stamp DESC)
                 FILTER (WHERE boolean_value IS NOT NULL))[1])
               WHEN 'datetime' THEN to_jsonb((array_agg(datetime_value ORDER BY points.stamp DESC)
                 FILTER (WHERE datetime_value IS NOT NULL))[1])
             END AS last_value,
             CASE WHEN CAST(:include_source_refs AS boolean) THEN
               array_agg(DISTINCT points.source_ref_id::text ORDER BY points.source_ref_id::text)
             ELSE ARRAY[]::text[] END AS source_ref_ids
      FROM points
      JOIN anchored USING (owner_id, window_key, stamp)
      GROUP BY points.owner_id, points.window_key, anchored.group_values, points.property_name
    ), value_objects AS MATERIALIZED (
      SELECT owner_id, window_key, group_values,
             jsonb_object_agg(property_name, jsonb_build_object(
               'count', value_count,
               'numeric_count', numeric_count,
               'numbers', '[]'::jsonb,
               'sum', numeric_sum, 'mean', numeric_mean,
               'min', minimum, 'max', maximum,
               'first', first_value, 'last', last_value,
               'source_ref_ids', COALESCE(to_jsonb(source_ref_ids), '[]'::jsonb)
             )) AS values
      FROM property_stats GROUP BY owner_id, window_key, group_values
    ), group_metadata AS MATERIALIZED (
      SELECT anchored.owner_id, anchored.window_key, anchored.group_values,
             count(*) AS observation_count,
             CASE CAST(:timestamp_mode AS text)
               WHEN 'none' THEN ARRAY[]::timestamp[]
               WHEN 'bounds' THEN CASE WHEN min(stamp) = max(stamp)
                 THEN ARRAY[min(stamp)] ELSE ARRAY[min(stamp), max(stamp)] END
               ELSE array_agg(stamp ORDER BY stamp)
             END AS timestamps
      FROM anchored
      GROUP BY anchored.owner_id, anchored.window_key, anchored.group_values
    ), grouped AS (
      SELECT group_metadata.*, value_objects.values
      FROM group_metadata JOIN value_objects USING (owner_id, window_key, group_values)
    )
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
      'owner_id', owner_id, 'window', NULLIF(window_key, ''), 'group', group_values,
      'observation_count', observation_count,
      'timestamps', timestamps, 'values', values
    ) ORDER BY owner_id, window_key, group_values::text), '[]'::jsonb)
    FROM grouped
    """
)


INCOMPLETE_COHORT_INPUTS_QUERY = text(
    f"""
    SELECT EXISTS (
      SELECT 1
      FROM entity_timeseries_observations observation
      WHERE NOT CAST(:skip_observations AS boolean)
        AND observation.project_id = :project_id
        AND observation.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
        AND observation.property_name = ANY(CAST(:property_names AS text[]))
        AND ({main_owned_sql("observation", table="entity_timeseries_observations")}
             OR {
        branch_owned_sql("observation", param="branch_id", table="entity_timeseries_observations")
    })
      UNION ALL
      SELECT 1
      FROM tabular_ontology_mappings mapping
      JOIN data_tables datatable ON datatable.id = mapping.datatable_id
      LEFT JOIN entity_timeseries_source_ref_coverage coverage
        ON coverage.mapping_id = mapping.id
       AND {
        same_scope_sql(
            "coverage.project_branch_id",
            "mapping.project_branch_id",
            left_table="entity_timeseries_source_ref_coverage",
            right_table="tabular_ontology_mappings",
        )
    }
      WHERE mapping.project_id = :project_id
        AND (CAST(:admitted_mapping_ids AS uuid[]) IS NULL OR
             mapping.id = ANY(CAST(:admitted_mapping_ids AS uuid[])))
        AND mapping.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
        AND mapping.status = 'active'
        AND datatable.archived_at IS NULL
        AND (
          {main_owned_sql("mapping", table="tabular_ontology_mappings")}
          OR {branch_owned_sql("mapping", param="branch_id", table="tabular_ontology_mappings")}
        )
        AND EXISTS (
          SELECT 1
          FROM jsonb_array_elements(
            COALESCE(mapping.mapping_config -> 'time_series_properties', '[]'::jsonb)
          ) configured
          WHERE configured ->> 'property' = ANY(CAST(:property_names AS text[]))
        )
        AND (
          (
            coverage.materialization_run_id IS NULL
            AND EXISTS (
              SELECT 1 FROM entity_timeseries_property_refs legacy
              WHERE legacy.mapping_id = mapping.id
                AND {
        same_scope_sql(
            "legacy.project_branch_id",
            "mapping.project_branch_id",
            left_table="entity_timeseries_property_refs",
            right_table="tabular_ontology_mappings",
        )
    }
                AND legacy.property_name = ANY(CAST(:property_names AS text[]))
            )
          )
          OR (
            coverage.materialization_run_id IS NOT NULL
            AND coverage.definition_count <> (
            SELECT count(*) FROM entity_timeseries_property_definitions sibling
            WHERE sibling.mapping_id = mapping.id
              AND {
        same_scope_sql(
            "sibling.project_branch_id",
            "mapping.project_branch_id",
            left_table="entity_timeseries_property_definitions",
            right_table="tabular_ontology_mappings",
        )
    }
              AND sibling.definition_fingerprint = coverage.definition_fingerprint
            )
          )
          OR (
            coverage.materialization_run_id IS NOT NULL
            AND coverage.source_count <> (
            SELECT count(*) FROM entity_timeseries_source_refs source
            WHERE source.mapping_id = mapping.id
              AND {
        same_scope_sql(
            "source.project_branch_id",
            "mapping.project_branch_id",
            left_table="entity_timeseries_source_refs",
            right_table="tabular_ontology_mappings",
        )
    }
              AND source.definition_fingerprint = coverage.definition_fingerprint
            )
          )
        )
      LIMIT 1
    )
    """
)


__all__ = [
    "INCOMPLETE_COHORT_INPUTS_QUERY",
    "UNIQUE_SOURCE_COHORT_SUMMARY_QUERY",
    "query_cohort_rows",
]


OVERLAPPING_COHORT_SUMMARY_QUERY = text(
    f"""
    WITH windows AS MATERIALIZED (
      SELECT * FROM unnest(
        CAST(:window_keys AS text[]), CAST(:window_starts AS timestamp[]),
        CAST(:window_ends AS timestamp[])
      ) AS requested(window_key, window_start, window_end)
    ), span AS MATERIALIZED (
      SELECT min(window_start) AS lo, max(window_end) AS hi FROM windows
    ), selected AS MATERIALIZED (
      SELECT * FROM unnest(CAST(:source_ref_ids AS uuid[]), CAST(:owner_ids AS uuid[]))
        AS chosen(source_ref_id, owner_id)
    ), points AS MATERIALIZED (
      SELECT selected.owner_id, windows.window_key, cache.source_ref_id, cache.property_name,
             cache.observed_at[position] AS stamp,
             CASE cache.value_type
               WHEN 'number' THEN CASE
                 WHEN cache.value_number[position] = 'NaN'::double precision
                   OR cache.value_number[position] = 'Infinity'::double precision
                   OR cache.value_number[position] = '-Infinity'::double precision
                 THEN 'null'::jsonb
                 ELSE to_jsonb(cache.value_number[position]) END
               WHEN 'string' THEN to_jsonb(cache.value_string[position])
               WHEN 'boolean' THEN to_jsonb(cache.value_boolean[position])
               WHEN 'datetime' THEN to_jsonb(cache.value_datetime[position])
             END AS value,
             row_number() OVER (
               PARTITION BY selected.owner_id, windows.window_key, cache.property_name,
                            cache.observed_at[position]
               ORDER BY cache.source_ref_id, position
             ) AS source_rank
      FROM selected
      JOIN entity_timeseries_source_refs source ON source.id = selected.source_ref_id
      JOIN data_tables datatable ON datatable.id = source.datatable_id
      JOIN entity_timeseries_cache cache ON cache.source_ref_id = selected.source_ref_id
      CROSS JOIN span
      CROSS JOIN LATERAL generate_subscripts(cache.observed_at, 1) position
      JOIN windows ON cache.observed_at[position] >= windows.window_start
                  AND cache.observed_at[position] <= windows.window_end
      WHERE source.project_id = :project_id
        AND source.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
        AND datatable.archived_at IS NULL
        AND datatable.live_transaction_id IS NOT NULL
        AND cache.source_transaction_id = datatable.live_transaction_id
        AND {cache_freshness_sql("cache", "source")}
        AND cache.property_name = ANY(CAST(:property_names AS text[]))
        AND (CAST(:denied_source_fields AS text[]) IS NULL OR
             (cache.source_ref_id::text || '/' || cache.property_name)
             <> ALL(CAST(:denied_source_fields AS text[])))
        -- Same window-span prune as ``cohort_queries``; see the comment there
        -- for the measurement and the sort invariant it relies on.
        AND (array_remove(cache.observed_at, NULL))[
              cardinality(array_remove(cache.observed_at, NULL))
            ] >= span.lo
        AND (array_remove(cache.observed_at, NULL))[1] <= span.hi
    ), aligned AS MATERIALIZED (
      SELECT owner_id, window_key, stamp,
             jsonb_object_agg(property_name, value) AS values,
             jsonb_object_agg(property_name, to_jsonb(source_ref_id::text)) AS sources
      FROM points WHERE source_rank = 1 GROUP BY owner_id, window_key, stamp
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
      SELECT unnest(CAST(:property_names AS text[])) AS property_name
    ), aggregates AS MATERIALIZED (
      SELECT anchored.owner_id, anchored.window_key, anchored.group_values,
             properties.property_name,
             count(*) FILTER (WHERE anchored.values ? properties.property_name
                               AND anchored.values -> properties.property_name <> 'null'::jsonb)
               AS value_count,
             array_agg((anchored.values ->> properties.property_name)::double precision)
               FILTER (WHERE jsonb_typeof(anchored.values -> properties.property_name) = 'number')
               AS numbers,
             min((anchored.values ->> properties.property_name)::double precision)
               FILTER (WHERE jsonb_typeof(anchored.values -> properties.property_name) = 'number')
               AS minimum,
             max((anchored.values ->> properties.property_name)::double precision)
               FILTER (WHERE jsonb_typeof(anchored.values -> properties.property_name) = 'number')
               AS maximum,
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
                 FILTER (WHERE anchored.sources ? properties.property_name)
             ELSE ARRAY[]::text[] END AS source_ref_ids
      FROM anchored CROSS JOIN properties
      GROUP BY anchored.owner_id, anchored.window_key, anchored.group_values,
               properties.property_name
    ), value_objects AS MATERIALIZED (
      SELECT owner_id, window_key, group_values,
             jsonb_object_agg(property_name, jsonb_build_object(
               'count', value_count,
               'numeric_count', COALESCE(cardinality(numbers), 0),
               'numbers', COALESCE(to_jsonb(numbers), '[]'::jsonb),
               'sum', NULL, 'mean', NULL,
               'min', minimum, 'max', maximum,
               'first', first_value, 'last', last_value,
               'source_ref_ids', COALESCE(to_jsonb(source_ref_ids), '[]'::jsonb)
             )) AS values
      FROM aggregates GROUP BY owner_id, window_key, group_values
    ), group_metadata AS MATERIALIZED (
      SELECT anchored.owner_id, anchored.window_key, anchored.group_values,
             count(*) AS observation_count,
             CASE CAST(:timestamp_mode AS text)
               WHEN 'none' THEN ARRAY[]::timestamp[]
               WHEN 'bounds' THEN CASE WHEN min(stamp) = max(stamp)
                 THEN ARRAY[min(stamp)] ELSE ARRAY[min(stamp), max(stamp)] END
               ELSE array_agg(stamp ORDER BY stamp)
             END AS timestamps
      FROM anchored
      GROUP BY anchored.owner_id, anchored.window_key, anchored.group_values
    ), grouped AS (
      SELECT group_metadata.*, value_objects.values
      FROM group_metadata JOIN value_objects USING (owner_id, window_key, group_values)
    )
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
      'owner_id', owner_id, 'window', NULLIF(window_key, ''), 'group', group_values,
      'observation_count', observation_count,
      'timestamps', timestamps, 'values', values
    ) ORDER BY owner_id, window_key, group_values::text), '[]'::jsonb)
    FROM grouped
    """
)
