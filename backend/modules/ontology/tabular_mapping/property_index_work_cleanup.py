"""Bounded reclamation after index success, including certified transfers."""

from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql

_ELIGIBLE = f"""
WITH RECURSIVE satisfied(id, mapping_id, project_id, tenant_id, project_branch_id) AS (
    SELECT parent.id, parent.mapping_id, parent.project_id,
           parent.tenant_id, parent.project_branch_id
    FROM tabular_ontology_materialization_runs parent
    JOIN tabular_ontology_property_index_runs child
      ON child.materialization_run_id = parent.id AND child.is_current
     AND child.mapping_id = parent.mapping_id AND child.project_id = parent.project_id
     AND child.tenant_id IS NOT DISTINCT FROM parent.tenant_id
     AND {
    same_scope_sql(
        "child.project_branch_id",
        "parent.project_branch_id",
        left_table="tabular_ontology_property_index_runs",
        right_table="tabular_ontology_materialization_runs",
    )
}
    WHERE child.status = 'completed'
      AND parent.execution_options -> 'property_index_coverage' ->> 'child_run_id' = child.id::text
      AND parent.execution_options -> 'property_index_work' ->> 'version' = '1'
    UNION
    SELECT parent.id, parent.mapping_id, parent.project_id,
           parent.tenant_id, parent.project_branch_id
    FROM tabular_ontology_materialization_runs parent
    JOIN satisfied successor
      -- Matches ix_tabular_ontology_runs_graph_refresh_superseded_by.
      ON parent.execution_options -> 'graph_refresh_after_property_index' ->> 'superseded_by'
         = successor.id::text
     AND parent.mapping_id = successor.mapping_id AND parent.project_id = successor.project_id
     AND parent.tenant_id IS NOT DISTINCT FROM successor.tenant_id
     AND {
    same_scope_sql(
        "parent.project_branch_id",
        "successor.project_branch_id",
        left_table="tabular_ontology_materialization_runs",
        right_table="tabular_ontology_materialization_runs",
    )
}
    WHERE parent.execution_options -> 'graph_refresh_after_property_index'
          ->> 'state' = 'superseded'
      AND parent.execution_options -> 'property_index_work' ->> 'version' = '1'
      AND NOT EXISTS (
          SELECT 1 FROM tabular_ontology_property_index_runs child
          WHERE child.materialization_run_id = parent.id AND child.is_current
            AND child.status NOT IN ('completed', 'failed', 'cancelled')
      )
)
"""

_PAGE = """
        , candidates AS (
            -- Walk satisfied runs in id order and read each one's primary-key
            -- range, so the page stops once it is full. Joining the walk's
            -- unordered output to the work table sorted every reclaimable row
            -- of every satisfied run before returning one page.
            SELECT page.materialization_run_id, page.generation, page.entity_id
            FROM (SELECT id FROM satisfied ORDER BY id) satisfied_run
            CROSS JOIN LATERAL (
                SELECT work.materialization_run_id, work.generation, work.entity_id
                FROM tabular_property_index_work_entities work
                WHERE work.materialization_run_id = satisfied_run.id
                ORDER BY work.generation, work.entity_id
                LIMIT :batch_size
                FOR UPDATE OF work SKIP LOCKED
            ) page
            LIMIT :batch_size
        )
"""


def reclaim_property_index_work(session: Session, *, batch_size: int = 5_000) -> int:
    """The existing minute maintenance transaction owns one nonblocking page."""
    if not 1 <= batch_size <= 10_000:
        raise ValueError("Property index work cleanup batch must be between 1 and 10000")
    result = session.execute(
        text(
            _ELIGIBLE
            + _PAGE
            + """
        DELETE FROM tabular_property_index_work_entities work
        USING candidates
        WHERE work.materialization_run_id = candidates.materialization_run_id
          AND work.generation = candidates.generation
          AND work.entity_id = candidates.entity_id
        """
        ),
        {"batch_size": batch_size},
    )
    return max(cast(CursorResult[Any], result).rowcount or 0, 0)
