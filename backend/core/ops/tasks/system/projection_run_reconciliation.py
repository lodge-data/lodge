"""Close projection runs whose backing materialization attempt died.

A tabular materialization stamps its projection run terminal at graceful
completion, but a worker killed mid-attempt (SIGKILL, deploy, cancel) leaves
the projection run in ``running`` forever — the Runs UI showed rows spinning
for six days. Retries also start a FRESH projection run per attempt, so a
retried materialization strands one zombie per dead attempt.

Scoped strictly to projection runs that carry a
``tabular_materialization_run_id`` in their metadata: other projectors own
their projection runs' lifecycles and are not swept here. A run is closed
only when its backing materialization run is terminal or gone AND the
projection run is old enough that no in-flight attempt could still own it.

Raw SQL on purpose: the sweep spans every branch and tenant (zombies are not
branch-local), and the predicate never mutates anything a live attempt
holds — an open materialization run (queued/running/stalled) shields its
projection runs.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.ontology.projection.contract import PROJECTION_RUN_STATUS_FAILED
from backend.modules.ontology.projection.stamping import stamp_projection_run_counts

#: No live attempt can still own a projection run this old whose backing
#: materialization run is already terminal: the run kind's lease dies within
#: minutes of the worker, and terminal status is stamped before this margin.
_STALE_AFTER_SQL = "interval '2 hours'"


def run_scheduled_projection_run_reconciliation(session: Session) -> int:
    result = session.execute(
        text(
            f"""
            UPDATE ontology_projection_runs pr
            SET status = '{PROJECTION_RUN_STATUS_FAILED}',
                completed_at = now(),
                failure_summary =
                    'closed by reconciliation: the backing materialization '
                    'attempt ended without closing this projection run '
                    '(worker killed, run cancelled, or attempt superseded)',
                stage_statuses = COALESCE(
                    (
                        SELECT jsonb_object_agg(
                            stage.key,
                            CASE WHEN stage.value->>'status' = 'running'
                                 THEN jsonb_set(stage.value, '{{status}}', '"failed"')
                                 ELSE stage.value END
                        )
                        FROM jsonb_each(pr.stage_statuses) AS stage(key, value)
                    ),
                    pr.stage_statuses
                )
            WHERE pr.status = 'running'
              AND pr.started_at < now() - {_STALE_AFTER_SQL}
              AND pr.metadata_json ? 'tabular_materialization_run_id'
              AND NOT EXISTS (
                  SELECT 1 FROM tabular_ontology_materialization_runs m
                  WHERE cast(m.id as text) =
                        pr.metadata_json->>'tabular_materialization_run_id'
                    AND m.status IN ('queued', 'running', 'stalled')
              )
            RETURNING pr.id
            """
        )
    )
    closed_ids = [row[0] for row in result]
    # A run closed here never reached completion, so it never stamped its
    # counts; stamp them now, or the runs list would show zeros for exactly
    # the runs whose output an operator most wants to see.
    for run_id in closed_ids:
        run = session.get(OntologyProjectionRun, run_id)
        if run is not None:
            stamp_projection_run_counts(session, run)
    return len(closed_ids)


__all__ = ["run_scheduled_projection_run_reconciliation"]
