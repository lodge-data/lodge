"""Record which ontology types and properties a published app's visitors read.

Creates ``public_app_type_reads``: one row per (publication, project read, kind,
type, property) a public app has read, with when it was first and last read.
The app data page lists them beside the types named in the app's code. Tenant
row security is installed like every other tenant table; the table is a
Main-only child of ``public_app_publications``.

Revision ID: 0899_public_app_type_reads
Revises: 0898_guest_sign_in_methods
"""

import sqlalchemy as sa
from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0899_public_app_type_reads"
down_revision = "0898_guest_sign_in_methods"
branch_labels = None
depends_on = None

_TABLE = "public_app_type_reads"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "publication_id",
            sa.Uuid(),
            sa.ForeignKey("public_app_publications.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "read_project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("type_name", sa.String(length=200), nullable=False),
        sa.Column("property_name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("first_read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('entity_type', 'relationship_type')", name="ck_public_app_type_reads_kind"
        ),
    )
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])
    op.create_index(f"ix_{_TABLE}_read_project_id", _TABLE, ["read_project_id"])
    op.create_index(
        "uq_public_app_type_reads_read",
        _TABLE,
        ["publication_id", "read_project_id", "kind", "type_name", "property_name"],
        unique=True,
    )

    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)
