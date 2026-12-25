"""Close owned projection audit rows with the backing run's terminal transition."""

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql


def close_terminal_materialization_projection(session: Session, *, run_id: uuid.UUID) -> None:
    """Use after the fenced terminal update, in its transaction.

    The backing run lock prevents another lease from taking ownership between
    these updates. Exact scope and source predicates prevent cross-branch or
    unrelated projector metadata from closing another audit record. Queued
    timeout retries retain their projection identity and cannot match here.

    Counts remain unstamped when finalization did not finish. Scanning outputs
    to invent a completion snapshot would delay recording the original failure.
    """
    same_branch = same_scope_sql(
        "projection.project_branch_id",
        "backing.project_branch_id",
        left_table="ontology_projection_runs",
        right_table="tabular_ontology_materialization_runs",
    )
    session.execute(
        text(
            """
        UPDATE ontology_projection_runs AS projection
        SET status = 'failed',
            updated_at = now(),
            completed_at = backing.completed_at,
            failure_summary = COALESCE(backing.error, 'Materialization ' || backing.status),
            metadata_json = projection.metadata_json || jsonb_build_object(
                'materialization_terminal_status', backing.status,
                'materialization_failure_kind', backing.failure_kind
            ),
            stage_statuses = COALESCE((
                SELECT jsonb_object_agg(stage.key,
                    CASE WHEN stage.value->>'status' = 'running'
                         THEN jsonb_set(stage.value, '{status}', '"failed"')
                         WHEN stage.value->>'status' = 'pending'
                         THEN stage.value || jsonb_build_object(
                             'status', 'skipped',
                             'reason', 'Backing materialization ended before this stage started'
                         )
                         ELSE stage.value END)
                FROM jsonb_each(CASE
                    WHEN jsonb_typeof(projection.stage_statuses) = 'object'
                    THEN projection.stage_statuses ELSE '{}'::jsonb
                END) AS stage(key, value)
            ), projection.stage_statuses)
        FROM tabular_ontology_materialization_runs AS backing
        WHERE backing.id = :run_id
          AND backing.status IN ('failed', 'cancelled')
          AND projection.status = 'running'
          AND projection.metadata_json->>'tabular_materialization_run_id' = backing.id::text
          AND projection.metadata_json->>'mapping_id' = backing.mapping_id::text
          AND projection.projector_id = 'tabular_entity_projector:' || backing.mapping_id::text
          AND projection.source_asset_kind = 'datatable'
          AND projection.source_asset_id = backing.datatable_id
          AND projection.project_id = backing.project_id
          AND projection.tenant_id IS NOT DISTINCT FROM backing.tenant_id
    """
            f"      AND {same_branch}\n"
        ),
        {"run_id": run_id},
    )
