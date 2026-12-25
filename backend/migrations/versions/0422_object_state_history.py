"""Observable operational state: dwell index and durable transition history.

``state_entered_at`` is what makes "in state X for longer than N" answerable at
all; before this the row recorded only the current state, so dwell had no data
to stand on.

``ontology_object_state_transitions`` is the durable history. ``domain_events``
carries the same information as a notification, but it is age-purged without a
guard (``core/ops/tasks/retention/ontology_history.py``), so a lifecycle view
built on it would silently lose history at the retention horizon.

Both new columns take a server default as well as a model default: a COPY-based
writer that omits the column would otherwise hit NotNullViolation.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0422"
down_revision = "0421"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ontology_object_states",
        sa.Column(
            "state_entered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.add_column(
        "ontology_object_states",
        sa.Column("previous_state", sa.String(length=64), nullable=True),
    )
    # Existing rows have no recorded entry moment. Seed from updated_at, which
    # is the closest truthful approximation: the last time the row changed, and
    # for a state row the last change is a state change.
    # Batched: an unqualified UPDATE rewrites every row and doubles the table
    # until vacuum. The DDL above is cheap (``now()`` is STABLE, so PG stores a
    # missing-value default rather than rewriting), so the backfill is the only
    # part that needs bounding.
    op.execute(
        """
        DO $$
        DECLARE touched integer;
        BEGIN
          LOOP
            UPDATE ontology_object_states SET state_entered_at = updated_at
            WHERE id IN (
              SELECT id FROM ontology_object_states
              WHERE updated_at IS NOT NULL AND state_entered_at <> updated_at
              LIMIT 5000
            );
            GET DIAGNOSTICS touched = ROW_COUNT;
            EXIT WHEN touched = 0;
          END LOOP;
        END $$;
        """
    )

    op.create_table(
        "ontology_object_state_transitions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "entity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("from_state", sa.String(length=64), nullable=True),
        sa.Column("to_state", sa.String(length=64), nullable=False),
        sa.Column(
            "entered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "actor_kind",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'system'"),
        ),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("operation_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_domain_event_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    # Names and column sets below match what the model's ``index=True`` and
    # ``TenantMixin`` generate. The test suite builds schema with
    # ``metadata.create_all`` and so cannot catch drift between these two
    # definitions; production runs alembic, so they have to be written to
    # agree by hand.
    op.create_index(
        "ix_ontology_object_state_transitions_tenant_id",
        "ontology_object_state_transitions",
        ["tenant_id"],
    )
    op.create_index(
        "ix_ontology_object_state_transitions_entity_id",
        "ontology_object_state_transitions",
        ["entity_id"],
    )
    op.create_index(
        "ix_object_state_transitions_entity",
        "ontology_object_state_transitions",
        ["entity_id", "entered_at"],
    )
    op.create_index(
        "ix_object_state_transitions_cohort",
        "ontology_object_state_transitions",
        ["tenant_id", "project_id", "to_state", "entered_at"],
    )
    op.create_index(
        "ix_object_state_transitions_branch",
        "ontology_object_state_transitions",
        ["project_branch_id"],
        postgresql_where=sa.text("project_branch_id IS NOT NULL"),
    )
    op.create_index(
        "ix_ontology_object_state_transitions_project_id",
        "ontology_object_state_transitions",
        ["project_id"],
    )
    op.create_index(
        "ix_ontology_object_state_transitions_operation_run_id",
        "ontology_object_state_transitions",
        ["operation_run_id"],
    )


def downgrade() -> None:
    op.drop_table("ontology_object_state_transitions")
    op.drop_column("ontology_object_states", "previous_state")
    op.drop_column("ontology_object_states", "state_entered_at")
