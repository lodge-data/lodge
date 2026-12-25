"""create document_consents table

Revision ID: 0078
Revises: 0077
Create Date: 2026-04-24 02:15:00.000000

Per-document consent tracking with grant/revoke lifecycle. The
read-path gate flips to 403 when any row for a document carries a
non-null ``revoked_at`` — a single subject withdrawing consent takes
the document offline.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0078"
down_revision: Union[str, None] = "0077"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("document_consents"):
        return
    op.create_table(
        "document_consents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        # SET NULL (not CASCADE) on document delete. The consent row
        # is itself a compliance audit artifact — 45 CFR §46 + GDPR
        # art. 7 require showing that consent was managed, even for
        # data that's since been destroyed. Orphaned rows keep the
        # withdrawal trail intact; operators who want to purge for
        # GDPR Art. 17 erasure run the user_erasure path, which
        # handles consent rows explicitly.
        sa.Column(
            "document_id",
            sa.Uuid(),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("subject_identifier", sa.String(length=256), nullable=True),
        sa.Column("basis", sa.String(length=64), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revocation_reason", sa.String(length=512), nullable=True),
        sa.Column("notes", sa.String(length=2048), nullable=True),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "document_id",
            "subject_identifier",
            name="uq_document_consent_subject",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_document_consents_document_id",
        "document_consents",
        ["document_id"],
    )
    op.create_index(
        "ix_document_consents_revoked_at",
        "document_consents",
        ["revoked_at"],
    )


def downgrade() -> None:
    if not _has_table("document_consents"):
        return
    op.drop_index("ix_document_consents_revoked_at", table_name="document_consents")
    op.drop_index("ix_document_consents_document_id", table_name="document_consents")
    op.drop_table("document_consents")
