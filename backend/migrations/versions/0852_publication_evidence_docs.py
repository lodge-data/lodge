"""Let a published app release chosen documents to its viewers as evidence.

Creates ``publication_evidence_documents``: the documents a hosted publication
or an external app releases, and who released each one. The table is new and
empty, so creating it and its indexes takes no lock on any live table beyond
the brief foreign-key locks of ``CREATE TABLE``. Its tenant policy is installed
like every tenant table's. No existing policy or row changes.

Revision ID: 0852_publication_evidence_docs
Revises: 0851_self_serve_billing
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0852_publication_evidence_docs"
down_revision = "0851_self_serve_billing"
branch_labels = None
depends_on = None

_TABLE = "publication_evidence_documents"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("publication_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("external_app_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("added_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["publication_id"], ["public_app_publications.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["external_app_id"], ["external_apps.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["added_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "num_nonnulls(publication_id, external_app_id) = 1",
            name="ck_publication_evidence_documents_one_app",
        ),
    )
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])
    op.create_index(f"ix_{_TABLE}_publication_id", _TABLE, ["publication_id"])
    op.create_index(f"ix_{_TABLE}_external_app_id", _TABLE, ["external_app_id"])
    op.create_index(f"ix_{_TABLE}_document_id", _TABLE, ["document_id"])
    for column, name in (("publication_id", "publication"), ("external_app_id", "external_app")):
        op.create_index(
            f"uq_{_TABLE}_{name}",
            _TABLE,
            [column, "document_id"],
            unique=True,
            postgresql_where=sa.text(f"{column} IS NOT NULL"),
        )
    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)
