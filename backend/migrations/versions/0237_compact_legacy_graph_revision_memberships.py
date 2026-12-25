"""compact legacy graph revision memberships

Revision ID: 0237
Revises: 0236
Create Date: 2026-05-31 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0237"
down_revision: Union[str, None] = "0236"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("entity_graph_revisions") or not _has_table(
        "entity_graph_revision_memberships"
    ):
        return
    connection = op.get_bind()
    revisions = connection.execute(
        sa.text(
            """
            SELECT id, parent_revision_id
            FROM entity_graph_revisions
            WHERE coalesce(metadata_json->>'membership_mode', '') != 'canonical_overrides'
            ORDER BY project_id ASC, revision_number ASC, created_at ASC, id ASC
            """
        )
    ).mappings()
    for revision_row in revisions:
        removed = _delete_redundant_memberships(
            revision_id=revision_row["id"],
            parent_revision_id=revision_row["parent_revision_id"],
        )
        connection.execute(
            sa.text(
                """
                UPDATE entity_graph_revisions
                SET metadata_json = (
                    (coalesce(metadata_json, '{}'::jsonb) - 'membership_count')
                    || jsonb_build_object(
                        'membership_mode', 'canonical_overrides',
                        'legacy_membership_compacted', true,
                        'legacy_membership_rows_removed', :removed
                    )
                ),
                updated_at = now()
                WHERE id = :revision_id
                """
            ),
            {"revision_id": revision_row["id"], "removed": removed},
        )


def _delete_redundant_memberships(
    *,
    revision_id: str,
    parent_revision_id: str | None,
) -> int:
    row = op.get_bind().execute(
        sa.text(
            """
            WITH RECURSIVE
            revision_chain AS (
                SELECT revision.id, revision.parent_revision_id, revision.revision_number
                FROM entity_graph_revisions revision
                WHERE revision.id = :parent_revision_id
                UNION ALL
                SELECT parent.id, parent.parent_revision_id, parent.revision_number
                FROM entity_graph_revisions parent
                JOIN revision_chain child ON child.parent_revision_id = parent.id
            ),
            parent_effective_memberships AS (
                SELECT
                    ranked.canonical_entity_id,
                    ranked.member_entity_id,
                    ranked.membership_status,
                    ranked.source_decision_id
                FROM (
                    SELECT
                        membership.canonical_entity_id,
                        membership.member_entity_id,
                        membership.membership_status,
                        membership.source_decision_id,
                        row_number() OVER (
                            PARTITION BY membership.member_entity_id
                            ORDER BY chain.revision_number DESC
                        ) AS row_number
                    FROM entity_graph_revision_memberships membership
                    JOIN revision_chain chain ON chain.id = membership.revision_id
                    WHERE membership.membership_status = 'merged'
                      AND membership.canonical_entity_id IS NOT NULL
                ) ranked
                WHERE ranked.row_number = 1
            ),
            deletable AS (
                SELECT current_membership.id
                FROM entity_graph_revision_memberships current_membership
                LEFT JOIN parent_effective_memberships parent_membership
                  ON parent_membership.member_entity_id = current_membership.member_entity_id
                WHERE current_membership.revision_id = :revision_id
                  AND current_membership.membership_status IN ('active', 'merged')
                  AND current_membership.canonical_entity_id IS NOT NULL
                  AND current_membership.canonical_entity_id = COALESCE(
                    parent_membership.canonical_entity_id,
                    current_membership.member_entity_id
                  )
            ),
            deleted AS (
                DELETE FROM entity_graph_revision_memberships membership
                USING deletable
                WHERE membership.id = deletable.id
                RETURNING 1
            )
            SELECT count(*)::bigint AS removed_count
            FROM deleted
            """
        ),
        {"revision_id": revision_id, "parent_revision_id": parent_revision_id},
    ).one()
    return int(row.removed_count or 0)


def downgrade() -> None:
    # Sparse canonical overrides are the authoritative representation. The
    # previous full-snapshot rows are redundant and cannot be reconstructed
    # without replaying historical revision activation state.
    return
