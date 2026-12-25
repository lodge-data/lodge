"""Persisted effective membership sets for activated graph revisions.

``effective_revision_membership_cte`` recursively walks a revision's parent
chain and window-ranks every membership delta on every execution — measured
at 0.2-0.3s per execution, and the hot ontology reads (facets, workspace
listing, entity list) each run it one to four times per request. Activation
computes exactly that answer and discarded it; this table stores it, written
in the activation transaction (``revision_effective_store``) and read by the
CTE's fast path with the recursive walk as automatic fallback for any
revision without rows (drafts, checkpoint parents, unbackfilled actives).

The backfill below materializes the set for every currently ACTIVE revision
so the fleet is fast immediately rather than after each project's next
activation. The INSERT is the same frozen CTE the application uses; a
project whose walk output is empty simply gets no rows, which the fast-path
guard treats as "fall back to the walk" — correct either way.

Contents are a cache: every delta write invalidates
(``invalidate_effective_memberships``) and every activation rewrites, so
downgrade is a plain DROP.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0466"
down_revision: Union[str, None] = "0465"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Frozen copy of effective_revision_membership_cte(include_self_overrides=True)
# as of this migration: migrations must not drift with application code.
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
    SELECT
        membership.canonical_entity_id,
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
    SELECT
        ranked.canonical_entity_id,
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
SELECT
    gen_random_uuid(), :tenant_id, now(), now(),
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
ON CONFLICT ON CONSTRAINT uq_entity_graph_effective_membership_member DO NOTHING
"""


def upgrade() -> None:
    op.create_table(
        "entity_graph_effective_memberships",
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
        sa.Column("canonical_entity_id", sa.Uuid(), nullable=False),
        sa.Column("member_entity_id", sa.Uuid(), nullable=False),
        sa.Column("membership_status", sa.String(length=32), nullable=False),
        sa.Column("source_decision_id", sa.Uuid(), nullable=True),
        sa.UniqueConstraint(
            "revision_id",
            "member_entity_id",
            name="uq_entity_graph_effective_membership_member",
        ),
    )
    op.create_index(
        "ix_entity_graph_effective_memberships_revision_id",
        "entity_graph_effective_memberships",
        ["revision_id"],
    )
    op.create_index(
        "ix_entity_graph_effective_memberships_canonical",
        "entity_graph_effective_memberships",
        ["revision_id", "canonical_entity_id"],
    )
    op.create_index(
        "ix_entity_graph_effective_memberships_tenant_id",
        "entity_graph_effective_memberships",
        ["tenant_id"],
    )

    connection = op.get_bind()
    active_revisions = connection.execute(
        sa.text(
            """
            SELECT revision.id, revision.tenant_id
            FROM entity_graph_revisions revision
            JOIN projects project
              ON project.active_entity_graph_revision_id = revision.id
            """
        )
    ).all()
    for row in active_revisions:
        connection.execute(
            sa.text(_BACKFILL_SQL),
            {"revision_id": row.id, "tenant_id": row.tenant_id},
        )


def downgrade() -> None:
    op.drop_table("entity_graph_effective_memberships")
