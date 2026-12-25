"""Cohort aggregation over one aligned matrix per normalized source."""

from typing import Literal

from sqlalchemy import text

from backend.modules.ontology.timeseries.cache_freshness import cache_freshness_sql

# Reduced reads still calculate sum and mean so numeric overflow raises the
# same error as the full summary. Other unrequested statistics are unnecessary.
_FULL_COUNTS = """             count(*) FILTER (WHERE number_value IS NOT NULL
               OR string_value IS NOT NULL OR boolean_value IS NOT NULL
               OR datetime_value IS NOT NULL) AS value_count,
             count(number_value) AS numeric_count,
             sum(number_value) AS numeric_sum,
             avg(number_value) AS numeric_mean,
             min(number_value) AS minimum, max(number_value) AS maximum,"""
_FIRST_VALUE = """             CASE min(points.value_type)
               WHEN 'number' THEN to_jsonb((array_agg(number_value ORDER BY points.stamp)
                 FILTER (WHERE number_value IS NOT NULL))[1])
               WHEN 'string' THEN to_jsonb((array_agg(string_value ORDER BY points.stamp)
                 FILTER (WHERE string_value IS NOT NULL))[1])
               WHEN 'boolean' THEN to_jsonb((array_agg(boolean_value ORDER BY points.stamp)
                 FILTER (WHERE boolean_value IS NOT NULL))[1])
               WHEN 'datetime' THEN to_jsonb((array_agg(datetime_value ORDER BY points.stamp)
                 FILTER (WHERE datetime_value IS NOT NULL))[1])
             END AS first_value,"""
_LAST_STATS = """             sum(number_value) AS numeric_sum,
             avg(number_value) AS numeric_mean,"""
_LAST_VALUE = """             CASE min(points.value_type)
               WHEN 'number' THEN to_jsonb((array_agg(number_value ORDER BY points.stamp DESC)
                 FILTER (WHERE number_value IS NOT NULL))[1])
               WHEN 'string' THEN to_jsonb((array_agg(string_value ORDER BY points.stamp DESC)
                 FILTER (WHERE string_value IS NOT NULL))[1])
               WHEN 'boolean' THEN to_jsonb((array_agg(boolean_value ORDER BY points.stamp DESC)
                 FILTER (WHERE boolean_value IS NOT NULL))[1])
               WHEN 'datetime' THEN to_jsonb((array_agg(datetime_value ORDER BY points.stamp DESC)
                 FILTER (WHERE datetime_value IS NOT NULL))[1])
             END AS last_value"""
_SOURCE_REFS = """, CASE WHEN CAST(:include_source_refs AS boolean) THEN
               array_agg(DISTINCT points.source_ref_id::text ORDER BY points.source_ref_id::text)
             ELSE ARRAY[]::text[] END AS source_ref_ids"""
_FULL_VALUES = """               'count', value_count,
               'numeric_count', numeric_count,
               'numbers', '[]'::jsonb,
               'sum', numeric_sum, 'mean', numeric_mean,
               'min', minimum, 'max', maximum,
               'first', first_value, 'last', last_value,
               'source_ref_ids', COALESCE(to_jsonb(source_ref_ids), '[]'::jsonb)
"""
_LAST_VALUES = """               'numbers', '[]'::jsonb, 'sum', numeric_sum, 'mean', numeric_mean,
               'last', last_value
"""
_FIRST_LAST_VALUES = """               'numbers', '[]'::jsonb,
               'sum', numeric_sum, 'mean', numeric_mean,
               'first', first_value, 'last', last_value
"""


def _query(*, mode: Literal["full", "last", "first_last"]):
    if mode == "last":
        statistics, references, values = _LAST_STATS, "", _LAST_VALUES
    elif mode == "first_last":
        statistics, references, values = f"{_LAST_STATS}\n{_FIRST_VALUE}", "", _FIRST_LAST_VALUES
    else:
        statistics = f"{_FULL_COUNTS}\n{_FIRST_VALUE}"
        references, values = _SOURCE_REFS, _FULL_VALUES
    return text(
        f"""
    WITH windows AS MATERIALIZED (
      SELECT * FROM unnest(
        CAST(:window_keys AS text[]), CAST(:window_starts AS timestamp[]),
        CAST(:window_ends AS timestamp[])
      ) AS requested(window_key, window_start, window_end)
    ), selected AS MATERIALIZED (
      SELECT * FROM unnest(CAST(:source_ref_ids AS uuid[]), CAST(:owner_ids AS uuid[]))
        AS chosen(source_ref_id, owner_id)
    ), points AS MATERIALIZED (
      SELECT selected.owner_id, windows.window_key, matrix.source_ref_id,
             requested.property_name, requested.value_type,
             matrix.observed_at[position] AS stamp,
             CASE WHEN requested.value_type = 'number'
                    AND matrix.value_number[requested.property_index][position] NOT IN (
                      'NaN'::double precision, 'Infinity'::double precision,
                      '-Infinity'::double precision
                    )
                  THEN matrix.value_number[requested.property_index][position] END AS number_value,
             CASE WHEN requested.value_type = 'string'
                  THEN matrix.value_string[requested.property_index][position] END AS string_value,
             CASE WHEN requested.value_type = 'boolean'
                  THEN matrix.value_boolean[requested.property_index][position]
                  END AS boolean_value,
             CASE WHEN requested.value_type = 'datetime'
                  THEN matrix.value_datetime[requested.property_index][position]
                  END AS datetime_value
      FROM selected
      JOIN entity_timeseries_source_refs source ON source.id = selected.source_ref_id
      JOIN data_tables datatable ON datatable.id = source.datatable_id
      JOIN entity_timeseries_source_cache matrix
        ON matrix.source_ref_id = selected.source_ref_id
       AND matrix.entity_id = source.entity_id
       AND matrix.mapping_id = source.mapping_id
       AND matrix.tenant_id IS NOT DISTINCT FROM source.tenant_id
      CROSS JOIN LATERAL (
        SELECT available.property_name, available.value_type, available.property_index
        FROM unnest(matrix.property_names, matrix.value_types) WITH ORDINALITY
          AS available(property_name, value_type, property_index)
        WHERE available.property_name = ANY(CAST(:property_names AS text[]))
      ) requested
      CROSS JOIN LATERAL generate_subscripts(matrix.observed_at, 1) position
      JOIN windows ON matrix.observed_at[position] >= windows.window_start
                  AND matrix.observed_at[position] <= windows.window_end
      WHERE source.project_id = :project_id
        AND source.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
        AND datatable.archived_at IS NULL
        AND datatable.live_transaction_id IS NOT NULL
        AND matrix.source_transaction_id = datatable.live_transaction_id
        AND {cache_freshness_sql("matrix", "source")}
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
{statistics}
{_LAST_VALUE}{references}
      FROM points
      JOIN anchored USING (owner_id, window_key, stamp)
      GROUP BY points.owner_id, points.window_key, anchored.group_values, points.property_name
    ), value_objects AS MATERIALIZED (
      SELECT owner_id, window_key, group_values,
             jsonb_object_agg(property_name, jsonb_build_object(
{values}             )) AS values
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


SOURCE_MATRIX_COHORT_SUMMARY_QUERY = _query(mode="full")
SOURCE_MATRIX_LAST_COHORT_SUMMARY_QUERY = _query(mode="last")
SOURCE_MATRIX_FIRST_LAST_COHORT_SUMMARY_QUERY = _query(mode="first_last")

__all__ = [
    "SOURCE_MATRIX_COHORT_SUMMARY_QUERY",
    "SOURCE_MATRIX_FIRST_LAST_COHORT_SUMMARY_QUERY",
    "SOURCE_MATRIX_LAST_COHORT_SUMMARY_QUERY",
]
