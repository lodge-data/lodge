"""Make models assets inside one project-level Model Studio.

Revision ID: 0483
Revises: 0482
Create Date: 2026-08-26 12:40:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0483"
down_revision = "0482"
branch_labels = None
depends_on = None

_SEED_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'publication', 'bi_workspace', 'workflow_automation', 'ontology', 'app'"
)
_SNAPSHOT_KINDS = (
    "'network', 'qualitative', 'notebook', 'publication', 'document_workspace', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'workflow_automation', 'ontology', 'app'"
)
_TAB_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'ontology', 'publication', 'bi_workspace', 'workflow_automation', 'app'"
)


def _replace_kind_check(table: str, name: str, condition: str) -> None:
    bind = op.get_bind()
    if any(item["name"] == name for item in sa.inspect(bind).get_check_constraints(table)):
        op.drop_constraint(name, table, type_="check")
    op.execute(
        sa.text(f'ALTER TABLE "{table}" ADD CONSTRAINT "{name}" CHECK ({condition}) NOT VALID')
    )


def _set_workspace_constraints(*, include_model: bool) -> None:
    suffix = ", 'model'" if include_model else ""
    _replace_kind_check(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        f"seeded_workspace_kind IS NULL OR seeded_workspace_kind IN ({_SEED_KINDS}{suffix})",
    )
    _replace_kind_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        f"workspace_kind IN ({_SNAPSHOT_KINDS}{suffix})",
    )
    _replace_kind_check(
        "conversation_workspace_tabs",
        "ck_conversation_workspace_tabs_kind",
        f"workspace_kind IN ({_TAB_KINDS}{suffix})",
    )


def upgrade() -> None:
    # Model assets never owned workspace state. Retire only the incorrect UI
    # projections introduced by 0481; the model assets and lifecycle records remain.
    op.execute("DELETE FROM conversation_workspace_tabs WHERE workspace_kind = 'model'")
    op.execute("DELETE FROM workspace_snapshots WHERE workspace_kind = 'model'")
    op.execute(
        "UPDATE conversations SET seeded_workspace_kind = NULL, seeded_workspace_id = NULL "
        "WHERE seeded_workspace_kind = 'model'"
    )
    _set_workspace_constraints(include_model=False)

    op.create_table(
        "model_card_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("model_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("model_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("review_status", sa.String(length=32), nullable=False),
        sa.Column("risk_rating", sa.String(length=16), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("intended_uses", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("out_of_scope_uses", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("limitations", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "ethical_considerations", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("owners", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("tags", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("evidence_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approved_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "review_status IN ('draft','in_review','approved')",
            name="ck_model_card_revisions_review_status",
        ),
        sa.CheckConstraint(
            "risk_rating IN ('low','medium','high','critical')",
            name="ck_model_card_revisions_risk_rating",
        ),
        sa.ForeignKeyConstraint(["model_id"], ["model_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_version_id"], ["model_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "model_id",
            "model_version_id",
            "revision",
            "project_branch_id",
            name="uq_model_card_revisions_number",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_model_card_revisions_model_created",
        "model_card_revisions",
        ["model_id", "created_at"],
    )
    op.create_index(
        "ix_model_card_revisions_version",
        "model_card_revisions",
        ["model_version_id", "revision"],
    )


def downgrade() -> None:
    op.drop_index("ix_model_card_revisions_version", table_name="model_card_revisions")
    op.drop_index("ix_model_card_revisions_model_created", table_name="model_card_revisions")
    op.drop_table("model_card_revisions")
    _set_workspace_constraints(include_model=True)
