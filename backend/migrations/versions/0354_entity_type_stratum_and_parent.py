"""Add stratum and parent_type to entity type definitions.

Phase 1 of the schema re-architecture. Entity type definitions gain:

  - ``stratum`` — which of the schema layers the type belongs to
    ('world', 'operational', 'actor', 'evidence'). NOT NULL, defaults
    to 'world' so every existing type is a resolved real-world type
    until reclassified. Pinned by the ck_entity_type_def_stratum CHECK.
  - ``parent_type`` — nullable string reference (not FK) to another
    entity type's ``name`` in the same project; the DAG parent
    (subtype_of). Mirrors the from_entity_type/to_entity_type
    string-ref convention on relationship_type_definitions.

Additive and reversible: this changes DEFINITIONS only, never entity
rows, and does not alter resolution behavior. Project-specific
classification is applied out-of-band by
``backend/scripts/ontology/stratify_diocese_ontology.py``, never here.

Revision ID: 0354
Revises: 0353
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0354"
down_revision = "0353"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_type_definitions",
        sa.Column(
            "stratum",
            sa.String(length=16),
            nullable=False,
            server_default="world",
        ),
    )
    op.add_column(
        "entity_type_definitions",
        sa.Column(
            "parent_type",
            sa.String(length=64),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_entity_type_def_stratum",
        "entity_type_definitions",
        "stratum IN ('world','operational','actor','evidence')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_entity_type_def_stratum",
        "entity_type_definitions",
        type_="check",
    )
    op.drop_column("entity_type_definitions", "parent_type")
    op.drop_column("entity_type_definitions", "stratum")
