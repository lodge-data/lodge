"""Certify complete effective membership sets, including empty sets.

Revision ID: 0564
Revises: 0563
"""

import sqlalchemy as sa
from alembic import op

revision = "0564"
down_revision = "0563"
branch_labels = None
depends_on = None

_TABLE = "entity_graph_effective_membership_completions"

# Frozen copy of the effective membership walk. Migrations must not import
# mutable application SQL.
_BACKFILL_SQL = """
WITH RECURSIVE
revision_chain AS (
    SELECT revision.id, revision.parent_revision_id, revision.revision_number
    FROM entity_graph_revisions revision
    WHERE revision.id = :revision_id
    UNION ALL
    SELECT parent.id, parent.parent_revision_id, parent.revision_number
    FROM entity_graph_revisions parent
    JOIN revision_chain child ON child.parent_revision_id = parent.id
),
effective_ranked AS (
    SELECT membership.canonical_entity_id,
           membership.member_entity_id,
           membership.membership_status,
           membership.source_decision_id,
           chain.revision_number,
           row_number() OVER (
               PARTITION BY membership.member_entity_id
               ORDER BY chain.revision_number DESC
           ) AS row_number
    FROM entity_graph_revision_memberships membership
    JOIN revision_chain chain ON chain.id = membership.revision_id
    WHERE membership.membership_status = 'merged'
      AND membership.canonical_entity_id IS NOT NULL
),
effective_canonical_latest AS (
    SELECT ranked.canonical_entity_id,
           max(ranked.revision_number) AS revision_number
    FROM effective_ranked ranked
    WHERE ranked.row_number = 1
    GROUP BY ranked.canonical_entity_id
)
INSERT INTO entity_graph_effective_memberships (
    id, tenant_id, created_at, updated_at,
    revision_id, canonical_entity_id, member_entity_id,
    membership_status, source_decision_id
)
SELECT gen_random_uuid(), :tenant_id, now(), now(),
       :revision_id, ranked.canonical_entity_id, ranked.member_entity_id,
       ranked.membership_status, ranked.source_decision_id
FROM effective_ranked ranked
LEFT JOIN effective_canonical_latest canonical_use
  ON canonical_use.canonical_entity_id = ranked.member_entity_id
WHERE ranked.row_number = 1
  AND (
      canonical_use.revision_number IS NULL
      OR canonical_use.revision_number <= ranked.revision_number
  )
"""


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "revision_id",
            sa.Uuid(),
            sa.ForeignKey("entity_graph_revisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("membership_count", sa.Integer(), nullable=False),
        sa.UniqueConstraint(
            "revision_id",
            name="uq_entity_graph_effective_membership_completion_revision",
        ),
        sa.CheckConstraint(
            "membership_count >= 0",
            name="ck_entity_graph_effective_membership_completion_count",
        ),
    )
    op.create_index(
        "ix_entity_graph_effective_membership_completions_tenant_id",
        _TABLE,
        ["tenant_id"],
    )

    connection = op.get_bind()
    active_revisions = connection.execute(
        sa.text(
            """
            SELECT id, tenant_id
            FROM entity_graph_revisions
            WHERE status = 'active'
            """
        )
    ).all()
    for row in active_revisions:
        connection.execute(
            sa.text(
                "DELETE FROM entity_graph_effective_memberships WHERE revision_id = :revision_id"
            ),
            {"revision_id": row.id},
        )
        connection.execute(
            sa.text(_BACKFILL_SQL),
            {"revision_id": row.id, "tenant_id": row.tenant_id},
        )
        membership_count = connection.execute(
            sa.text(
                "SELECT count(*) FROM entity_graph_effective_memberships "
                "WHERE revision_id = :revision_id"
            ),
            {"revision_id": row.id},
        ).scalar_one()
        connection.execute(
            sa.text(
                f"""
                INSERT INTO {_TABLE} (
                    id, tenant_id, created_at, updated_at, revision_id, membership_count
                ) VALUES (
                    gen_random_uuid(), :tenant_id, now(), now(), :revision_id, :membership_count
                )
                """
            ),
            {
                "revision_id": row.id,
                "tenant_id": row.tenant_id,
                "membership_count": membership_count,
            },
        )


def downgrade() -> None:
    op.drop_table(_TABLE)
