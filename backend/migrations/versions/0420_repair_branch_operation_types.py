"""Repair operation types retained by partially promoted branch audits.

Revision ID: 0420
Revises: 0419
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0420"
down_revision = "0419"
branch_labels = None
depends_on = None

def upgrade() -> None:
    # A Main audit must not retain a foreign key to a definition that cleanup
    # is about to purge. When Main already owns the same active definition,
    # rebase the audit to it; otherwise promote the exact referenced definition.
    op.execute(
        sa.text(
            """
            UPDATE ontology_operation_runs AS run
               SET operation_type_id = main_type.id
              FROM ontology_operation_type_definitions AS branch_type
              JOIN ontology_operation_type_definitions AS main_type
                ON main_type.tenant_id = branch_type.tenant_id
               AND main_type.project_id = branch_type.project_id
               AND main_type.name = branch_type.name
               AND main_type.status = 'active'
               AND main_type.project_branch_id IS NULL
             WHERE run.project_branch_id IS NULL
               AND run.operation_type_id = branch_type.id
               AND branch_type.project_branch_id IN (
                    SELECT id
                      FROM project_branches
                     WHERE merged_at IS NOT NULL
               )
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE ontology_operation_type_definitions AS operation_type
               SET project_branch_id = NULL
             WHERE operation_type.project_branch_id IN (
                    SELECT id
                      FROM project_branches
                     WHERE merged_at IS NOT NULL
               )
               AND EXISTS (
                    SELECT 1
                      FROM ontology_operation_runs AS run
                     WHERE run.project_branch_id IS NULL
                       AND run.operation_type_id = operation_type.id
               )
               AND NOT EXISTS (
                    SELECT 1
                      FROM ontology_operation_type_definitions AS main_type
                     WHERE main_type.tenant_id = operation_type.tenant_id
                       AND main_type.project_id = operation_type.project_id
                       AND main_type.name = operation_type.name
                       AND main_type.status = 'active'
                       AND main_type.project_branch_id IS NULL
               )
            """
        )
    )

    # Migration 0419's cleanup retry may have reached this previously hidden
    # FK and failed. Preserve that audit row and enqueue another cleanup-only
    # attempt; the shared recovery loop performs the actual dispatch.
    op.execute(
        sa.text(
            """
            INSERT INTO project_branch_merge_runs (
                id, tenant_id, project_id, branch_id, action, status, stage,
                progress, report, cancel_requested, requested_by, deadline_at,
                dispatch_expires_at, created_at, updated_at
            )
            SELECT gen_random_uuid(), branch.tenant_id, branch.project_id,
                   branch.id, 'merge', 'queued', 'queued', '{}'::jsonb,
                   jsonb_build_object(
                       'commit_id', failed.report->>'commit_id',
                       'cleanup_retry', true,
                       'recovered_from_run_id', failed.id::text
                   ),
                   false, failed.requested_by,
                   CURRENT_TIMESTAMP + interval '6 hours', CURRENT_TIMESTAMP,
                   CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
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
    # Promoted audit dependencies and cleanup recovery are safe on 0419.
    pass
