"""The source publications a time-series summary is built from, as SQL and as a fence.

A packed summary projection is a function of the project's active tabular
mappings: each one's version, its data table's live transaction, its property
definitions and its coverage run. ``SUMMARY_SOURCES_SQL`` selects one row per
active mapping with exactly those columns. Two readers use it:

* ``summary_result_cache.summary_cache_context`` hashes the rows (with the graph
  revision) into the revision that keys the packed projection;
* the response cache's fence probe (``read_cache/fence.py``) selects the rows in
  the same statement as the data version, as the cohort read's fence extension
  (``api/ontology/entity_cohort_cache.cohort_fence_extensions``), so a cached
  cohort read learns whether its summary inputs moved without another round trip.
  ``sources_fence`` turns those rows into the fence component.

The rows are read raw on every use: the version triggers do not see these tables
(a data table's live transaction moves on every commit, mapped or not), so no
in-process memo of them could be proven current.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    main_owned_sql,
    same_scope_sql,
)

#: One row per active mapping of ``:project_id`` and ``:tenant_id`` visible from the
#: branch bound to ``:branch_id`` (NULL on Main), ordered by mapping id.
SUMMARY_SOURCES_SQL = f"""
    SELECT mapping.id AS mapping_id, mapping.version, mapping.updated_at AS mapping_updated_at,
           mapping.project_branch_id, datatable.live_transaction_id,
           coverage.materialization_run_id, coverage.definition_fingerprint,
           coverage.source_count, coverage.definition_count,
           coverage.updated_at AS coverage_updated_at
      FROM tabular_ontology_mappings mapping
      JOIN data_tables datatable ON datatable.id = mapping.datatable_id
      JOIN entity_timeseries_property_definitions definition
        ON definition.mapping_id = mapping.id
       AND {
    same_scope_sql(
        "definition.project_branch_id",
        "mapping.project_branch_id",
        left_table="entity_timeseries_property_definitions",
        right_table="tabular_ontology_mappings",
    )
}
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
       AND coverage.tenant_id IS NOT DISTINCT FROM mapping.tenant_id
     WHERE mapping.project_id = :project_id
       AND mapping.tenant_id IS NOT DISTINCT FROM :tenant_id
       AND mapping.status = 'active'
       AND (
         {main_owned_sql("mapping", table="tabular_ontology_mappings")}
         OR {branch_owned_sql("mapping", param="branch_id", table="tabular_ontology_mappings")}
       )
       AND datatable.archived_at IS NULL
     GROUP BY mapping.id, mapping.version, mapping.updated_at,
              mapping.project_branch_id, datatable.live_transaction_id,
              coverage.materialization_run_id, coverage.definition_fingerprint,
              coverage.source_count, coverage.definition_count, coverage.updated_at
     ORDER BY mapping.id
"""

#: Whether ``:project_id`` holds direct observations, which no summary revision fences.
DIRECT_OBSERVATIONS_SQL = """
    SELECT EXISTS (
      SELECT 1 FROM entity_timeseries_observations
       WHERE project_id = :project_id
         AND tenant_id IS NOT DISTINCT FROM :tenant_id
    )
"""

# A projection only reads its requested temporal properties. Observations on
# other properties do not make that projection incomplete.
DIRECT_SUMMARY_OBSERVATIONS_SQL = """
    SELECT EXISTS (
      SELECT 1 FROM entity_timeseries_observations
       WHERE project_id = :project_id
         AND tenant_id IS NOT DISTINCT FROM :tenant_id
         AND property_name = ANY(CAST(:property_names AS text[]))
    )
"""

#: A digest of source rows ``source`` (``to_jsonb`` of each whole row, in mapping
#: order), or NULL when there is none or one has no completed coverage run.
SOURCES_DIGEST_SQL = """
      CASE WHEN count(*) > 0 AND bool_and(source.materialization_run_id IS NOT NULL)
           THEN encode(sha256(convert_to(
                string_agg(to_jsonb(source)::text, ',' ORDER BY source.mapping_id), 'UTF8'
           )), 'hex')
      END
"""

#: The fence probe's one column: the sources' digest, or NULL when nothing fences the
#: projection. A project with direct observations never reads the sources.
FENCE_COLUMNS_SQL = f"""
      (CASE WHEN ({DIRECT_OBSERVATIONS_SQL}) THEN NULL
            ELSE (SELECT {SOURCES_DIGEST_SQL} FROM ({SUMMARY_SOURCES_SQL}) source)
       END) AS summary_sources_digest
"""


def sources_available(rows: Sequence[Mapping[Any, Any]]) -> bool:
    """Whether every source has a completed coverage run (and there is at least one)."""

    return bool(rows) and all(row["materialization_run_id"] is not None for row in rows)


def sources_fence(digest: str | None) -> str | None:
    """The cohort fence component for a sources digest, or ``None`` when nothing fences them.

    ``None`` when any direct observation exists or a source has no completed
    coverage. This response-cache fence is more conservative than the projection
    guard, which checks only the requested properties. The graph revision that the
    projection revision also hashes is left out on purpose: it is versioned by the
    data version, which every fence already carries.
    """

    return f"summary:{digest}" if digest is not None else None


__all__ = [
    "DIRECT_OBSERVATIONS_SQL",
    "DIRECT_SUMMARY_OBSERVATIONS_SQL",
    "FENCE_COLUMNS_SQL",
    "SOURCES_DIGEST_SQL",
    "SUMMARY_SOURCES_SQL",
    "sources_available",
    "sources_fence",
]
