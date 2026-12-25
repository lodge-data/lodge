"""Record branch facts written on Main rows the branch did not copy.

Creates ``project_branch_foreign_targets`` and installs, on every fact table
with a branch label and an entity or relationship target, a statement-level
AFTER INSERT trigger (transition table) and a filtered row-level AFTER UPDATE
trigger that register ``(branch, table, kind, target)`` whenever a branch row
points at a target that does not carry its label. A merge then finds these
facts in O(changes) instead of scanning every branch fact.

The DDL comes from ``backend/migrations/foreign_target_triggers.py``;
``FOREIGN_TARGET_COLUMNS`` is the snapshot of the covered columns at this
revision. Existing
branches are registered by ``backend/scripts/backfills/backfill_branch_foreign_targets.py``.

Revision ID: 0599
Revises: 0598
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

from backend.migrations.foreign_target_triggers import ForeignTargetColumn, families
from backend.migrations.generated_triggers import drop_statements, install_statements

revision = "0599"
down_revision = "0598"
branch_labels = None
depends_on = None

FOREIGN_TARGET_COLUMNS = tuple(
    ForeignTargetColumn(table, column, kind)
    for table, column, kind in (
        ("entity_document_contributions", "entity_id", "entity"),
        ("entity_document_contributions", "relationship_id", "relationship"),
        ("entity_embeddings", "entity_id", "entity"),
        ("entity_geo_positions", "entity_id", "entity"),
        ("entity_identifier_claims", "entity_id", "entity"),
        ("entity_profiles", "entity_id", "entity"),
        ("entity_tabular_contributions", "entity_id", "entity"),
        ("entity_tabular_contributions", "relationship_id", "relationship"),
        ("entity_timeseries_observations", "entity_id", "entity"),
        ("entity_timeseries_property_refs", "entity_id", "entity"),
        ("entity_timeseries_source_refs", "entity_id", "entity"),
        ("ontology_entity_contributions", "canonical_entity_id", "entity"),
        ("ontology_object_states", "entity_id", "entity"),
        ("ontology_property_provenance", "entity_id", "entity"),
        ("ontology_property_provenance", "relationship_id", "relationship"),
        ("ontology_property_values", "entity_id", "entity"),
        ("ontology_property_values", "relationship_id", "relationship"),
        ("ontology_relationship_contributions", "relationship_id", "relationship"),
        ("tabular_relationship_assertions", "relationship_id", "relationship"),
    )
)


def upgrade() -> None:
    op.create_table(
        "project_branch_foreign_targets",
        sa.Column(
            "branch_id",
            UUID(as_uuid=True),
            sa.ForeignKey("project_branches.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("table_name", sa.Text(), primary_key=True),
        sa.Column("target_kind", sa.Text(), primary_key=True),
        sa.Column("target_id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "target_kind IN ('entity','relationship')",
            name="ck_project_branch_foreign_target_kind",
        ),
    )
    op.create_index(
        "ix_project_branch_foreign_targets_project_id",
        "project_branch_foreign_targets",
        ["project_id"],
    )
    for statement in install_statements(families(FOREIGN_TARGET_COLUMNS)):
        op.execute(statement)


def downgrade() -> None:
    for statement in drop_statements(families(FOREIGN_TARGET_COLUMNS)):
        op.execute(statement)
    op.drop_table("project_branch_foreign_targets")
