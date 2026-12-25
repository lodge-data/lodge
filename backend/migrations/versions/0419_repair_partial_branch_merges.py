"""Repair audit targets and conversations from partial branch merges.

Revision ID: 0419
Revises: 0418
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0419"
down_revision = "0418"
branch_labels = None
depends_on = None

_PARTIALLY_PROMOTED_BRANCHES = """
SELECT id
  FROM project_branches
 WHERE merged_at IS NOT NULL
"""


def upgrade() -> None:
    # A generic branch-resource promotion could make an operation run
    # Main-owned before rebasing its restrictive target FK. Recover the stable
    # entity identity from the branch change ledger.
    op.execute(
        sa.text(
            f"""
            UPDATE ontology_operation_runs AS run
               SET target_entity_id = change.logical_resource_id
              FROM project_branch_changes AS change
             WHERE run.project_branch_id IS NULL
               AND change.branch_id IN ({_PARTIALLY_PROMOTED_BRANCHES})
               AND change.project_id = run.project_id
               AND change.resource_kind = 'entity'
               AND change.resource_id = run.target_entity_id
               AND change.resource_id <> change.logical_resource_id
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            UPDATE ontology_operation_runs AS run
               SET target_entity_ids = (
                    SELECT COALESCE(
                               jsonb_agg(
                                   COALESCE(change.logical_resource_id::text, item.value)
                                   ORDER BY item.ordinality
                               ),
                               '[]'::jsonb
                           )
                      FROM jsonb_array_elements_text(run.target_entity_ids)
                           WITH ORDINALITY AS item(value, ordinality)
                      LEFT JOIN project_branch_changes AS change
                        ON change.project_id = run.project_id
                       AND change.resource_kind = 'entity'
                       AND change.resource_id::text = item.value
                       AND change.resource_id <> change.logical_resource_id
                       AND change.branch_id IN ({_PARTIALLY_PROMOTED_BRANCHES})
               )
             WHERE run.project_branch_id IS NULL
               AND EXISTS (
                    SELECT 1
                      FROM jsonb_array_elements_text(run.target_entity_ids) AS target(value)
                      JOIN project_branch_changes AS change
                        ON change.project_id = run.project_id
                       AND change.resource_kind = 'entity'
                       AND change.resource_id::text = target.value
                       AND change.resource_id <> change.logical_resource_id
                       AND change.branch_id IN ({_PARTIALLY_PROMOTED_BRANCHES})
               )
            """
        )
    )

    # Audit children belong with their now-Main operation run.
    op.execute(
        sa.text(
            f"""
            UPDATE ontology_operation_events AS event
               SET project_branch_id = NULL
              FROM ontology_operation_runs AS run
             WHERE event.project_branch_id IN ({_PARTIALLY_PROMOTED_BRANCHES})
               AND event.operation_run_id = run.id
               AND run.project_branch_id IS NULL
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            UPDATE ontology_projection_runs AS projection
               SET project_branch_id = NULL
             WHERE projection.project_branch_id IN ({_PARTIALLY_PROMOTED_BRANCHES})
               AND projection.source_asset_kind = 'ontology_operation'
               AND EXISTS (
                    SELECT 1
                      FROM ontology_operation_runs AS run
                     WHERE run.id = projection.source_asset_id
                       AND run.project_branch_id IS NULL
               )
            """
        )
    )

    # Conversations are user-owned. Rehome them before exposing partially
    # promoted branches for cleanup retry.
    op.execute(
        sa.text(
            f"""
            UPDATE conversations AS conversation
               SET active_tab_id = NULL
             WHERE conversation.project_branch_id IN ({_PARTIALLY_PROMOTED_BRANCHES})
                OR conversation.active_tab_id IN (
                    SELECT id
                      FROM conversation_workspace_tabs
                     WHERE project_branch_id IN ({_PARTIALLY_PROMOTED_BRANCHES})
                )
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            UPDATE conversation_workspace_tabs
               SET closed_at = COALESCE(closed_at, CURRENT_TIMESTAMP),
                   project_branch_id = NULL
             WHERE project_branch_id IN ({_PARTIALLY_PROMOTED_BRANCHES})
            """
        )
    )
    for table in ("conversation_agent_goals", "messages", "conversations"):
        op.execute(
            sa.text(
                f"""
                UPDATE {table}
                   SET project_branch_id = NULL
                 WHERE project_branch_id IN ({_PARTIALLY_PROMOTED_BRANCHES})
                """
            )
        )

    # A failed post-promotion purge is cleanup-pending, not merged. The merge
    # runner recognizes merged_at and resumes only the idempotent purge.
    op.execute(
        sa.text(
            """
            UPDATE project_branches AS branch
               SET status = 'merging'
             WHERE branch.merged_at IS NOT NULL
               AND branch.status = 'merged'
               AND EXISTS (
                    SELECT 1
                      FROM project_branch_merge_runs AS run
                     WHERE run.branch_id = branch.id
                       AND run.action = 'merge'
                       AND run.status = 'failed'
               )
               AND EXISTS (
                    SELECT 1
                      FROM project_branch_changes AS change
                     WHERE change.branch_id = branch.id
               )
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO project_branch_merge_runs (
                id,
                tenant_id,
                project_id,
                branch_id,
                action,
                status,
                stage,
                progress,
                report,
                cancel_requested,
                requested_by,
                deadline_at,
                dispatch_expires_at,
                created_at,
                updated_at
            )
            SELECT gen_random_uuid(),
                   branch.tenant_id,
                   branch.project_id,
                   branch.id,
                   'merge',
                   'queued',
                   'queued',
                   '{}'::jsonb,
                   jsonb_build_object(
                       'commit_id', failed.report->>'commit_id',
                       'cleanup_retry', true,
                       'recovered_from_run_id', failed.id::text
                   ),
                   false,
                   failed.requested_by,
                   CURRENT_TIMESTAMP + interval '6 hours',
                   CURRENT_TIMESTAMP,
                   CURRENT_TIMESTAMP,
                   CURRENT_TIMESTAMP
              FROM project_branches AS branch
              JOIN LATERAL (
                    SELECT run.*
                      FROM project_branch_merge_runs AS run
                     WHERE run.branch_id = branch.id
                       AND run.action = 'merge'
                       AND run.status = 'failed'
                     ORDER BY run.created_at DESC
                     LIMIT 1
                   ) AS failed ON true
             WHERE branch.status = 'merging'
               AND branch.merged_at IS NOT NULL
               AND NOT EXISTS (
                    SELECT 1
                      FROM project_branch_merge_runs AS active
                     WHERE active.branch_id = branch.id
                       AND active.status IN ('queued', 'running', 'stalled', 'cancelling')
               )
            """
        )
    )


def downgrade() -> None:
    # Stable Main target identities and user-owned conversation rehoming cannot
    # be reconstructed safely. Branch cleanup remains valid on older code.
    pass
