"""Geofences as objects: occupancy memory and the three zone triggers.

Two changes that only make sense together.

``geofence_occupancies`` gives fence rules memory. Containment is a pure
function of the current placements, so without a row recording that a stay is
already open, "a truck entered the yard" fires on every sweep for as long as
the truck is parked.

``ck_operational_rule_trigger_kind`` is widened to admit the three zone kinds.
Dropped and re-added rather than altered because Postgres has no ALTER for a
CHECK's expression.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0431"
down_revision = "0430"
branch_labels = None
depends_on = None

_TRIGGER_KINDS_BEFORE = (
    "trigger_kind IN ('state_entered','state_dwell','property_changed',"
    "'operation_outcome','schedule')"
)
_TRIGGER_KINDS_AFTER = (
    "trigger_kind IN ('state_entered','state_dwell','property_changed',"
    "'operation_outcome','schedule','zone_entered','zone_exited','zone_dwell')"
)


def upgrade() -> None:
    op.create_table(
        "geofence_occupancies",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "geofence_entity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "entity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # server_default on the MIGRATION as well as the model. A Core INSERT
        # and a COPY never run the mapper hooks, so a NOT NULL column defaulted
        # only in Python fails the COPY with NotNullViolation. This repo has hit
        # that twice; both columns carry it on both sides.
        sa.Column(
            "entered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("exited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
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
    # NULLS NOT DISTINCT is the single most load-bearing flag in this file.
    # ``project_branch_id`` is NULL for Main, and under Postgres's default
    # (nulls distinct) every Main row is distinct from every other Main row
    # whatever the other two columns say -- so this index would constrain
    # NOTHING on Main. The sweep's reconciliation would then find no open
    # occupancy to match, open a fresh one on every tick, and ``entered_at``
    # would forever be one tick ago: no arrival would ever be a repeat and no
    # dwell would ever reach its threshold. Pinned by
    # backend/tests/unit/network/test_geofence_occupancy_constraints.py, which asserts
    # the SECOND open stay raises IntegrityError -- without the flag that test
    # passes silently.
    op.create_index(
        "uq_geofence_occupancy_open",
        "geofence_occupancies",
        ["geofence_entity_id", "entity_id", "project_branch_id"],
        unique=True,
        postgresql_where=sa.text("exited_at IS NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_geofence_occupancies_open",
        "geofence_occupancies",
        ["project_id", "tenant_id", "geofence_entity_id", "entered_at", "project_branch_id"],
        postgresql_where=sa.text("exited_at IS NULL"),
    )
    op.create_index(
        "ix_geofence_occupancies_entity",
        "geofence_occupancies",
        ["entity_id", "entered_at"],
    )
    op.create_index(
        "ix_geofence_occupancies_project_id", "geofence_occupancies", ["project_id"]
    )
    op.create_index(
        "ix_geofence_occupancies_tenant_id", "geofence_occupancies", ["tenant_id"]
    )

    op.drop_constraint(
        "ck_operational_rule_trigger_kind", "operational_rules", type_="check"
    )
    op.create_check_constraint(
        "ck_operational_rule_trigger_kind",
        "operational_rules",
        _TRIGGER_KINDS_AFTER,
    )


def downgrade() -> None:
    # Zone rules are deleted rather than left behind. Narrowing the CHECK with
    # rows that violate it would fail the ALTER outright, and leaving disabled
    # zone rules in a schema with no zone dispatcher would be a rule that can
    # never fire and nothing to say so.
    op.execute(
        "DELETE FROM operational_rule_firings WHERE rule_id IN ("
        "SELECT id FROM operational_rules WHERE trigger_kind IN "
        "('zone_entered','zone_exited','zone_dwell'))"
    )
    op.execute(
        "DELETE FROM operational_rules WHERE trigger_kind IN "
        "('zone_entered','zone_exited','zone_dwell')"
    )
    op.drop_constraint(
        "ck_operational_rule_trigger_kind", "operational_rules", type_="check"
    )
    op.create_check_constraint(
        "ck_operational_rule_trigger_kind",
        "operational_rules",
        _TRIGGER_KINDS_BEFORE,
    )
    op.drop_table("geofence_occupancies")
