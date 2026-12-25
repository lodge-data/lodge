"""project library references on ontology_schemas

Revision ID: 0106
Revises: 0105
Create Date: 2026-04-28 00:00:00.000000

The project-extension surface that bridges PR-23.1's tenant
entity type library + PR-23.2's tenant relationship type library
to the per-project ontology. Each project can now:

1. **Reference library types** by id — pulls in canonical
   tenant definitions (Person, Organization, Publication,
   etc.) without copying them into the project's local JSONB.
2. **Keep its existing local types** in the existing
   ``ontology_schemas.entity_types`` / ``relationship_types``
   JSONB blobs — unchanged behavior, no migration of existing
   data.

The "effective ontology" for a project is referenced library
types ∪ local JSONB types. A service helper resolves both into
a combined view; admin UIs render them with a "library" /
"local" badge.

Migration is purely additive: two new JSONB columns on
``ontology_schemas`` defaulting to ``[]``. Existing per-project
schemas continue to work exactly as before.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0106"
down_revision: Union[str, None] = "0105"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return any(c["name"] == column for c in insp.get_columns(table))


def upgrade() -> None:
    if not _has_column("ontology_schemas", "referenced_entity_type_ids"):
        op.add_column(
            "ontology_schemas",
            sa.Column(
                "referenced_entity_type_ids",
                sa.dialects.postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )
    if not _has_column("ontology_schemas", "referenced_relationship_type_ids"):
        op.add_column(
            "ontology_schemas",
            sa.Column(
                "referenced_relationship_type_ids",
                sa.dialects.postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )


def downgrade() -> None:
    if _has_column("ontology_schemas", "referenced_relationship_type_ids"):
        op.drop_column("ontology_schemas", "referenced_relationship_type_ids")
    if _has_column("ontology_schemas", "referenced_entity_type_ids"):
        op.drop_column("ontology_schemas", "referenced_entity_type_ids")
