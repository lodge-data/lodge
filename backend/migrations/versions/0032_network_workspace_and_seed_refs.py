"""add network_workspaces + polymorphic seed refs on conversations

Revision ID: 0032
Revises: 0031
Create Date: 2026-04-17 22:00:00.000000

Introduces ``NetworkWorkspace`` so every workspace kind (QDA, notebook,
network) is a first-class entity the user can browse and resume from
the artifacts gallery. Also generalizes how conversations record their
seed: the old JSONB ``seeded_workspace_state`` is dropped in favor of
a polymorphic ``(seeded_workspace_kind, seeded_workspace_id)`` pair so
the frontend can open any workspace by reference rather than by
embedded state.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032"
down_revision: Union[str, None] = "0031"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "network_workspaces",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column(
            "mapping_id",
            sa.Uuid(),
            sa.ForeignKey("network_mappings.id"),
            nullable=True,
        ),
        sa.Column(
            "settings_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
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
    op.create_index(
        "ix_network_workspaces_project_id",
        "network_workspaces",
        ["project_id"],
    )
    op.create_index(
        "ix_network_workspaces_mapping_id",
        "network_workspaces",
        ["mapping_id"],
    )
    op.create_check_constraint(
        "ck_network_workspaces_source",
        "network_workspaces",
        "source_type IN ('entities', 'mapping')",
    )

    # Polymorphic seed reference replaces the JSONB blob.
    op.add_column(
        "conversations",
        sa.Column("seeded_workspace_kind", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("seeded_workspace_id", sa.Uuid(), nullable=True),
    )
    op.create_index(
        "ix_conversations_seeded_workspace_id",
        "conversations",
        ["seeded_workspace_id"],
    )
    op.create_check_constraint(
        "ck_conversations_seeded_workspace_kind",
        "conversations",
        "seeded_workspace_kind IS NULL OR "
        "seeded_workspace_kind IN ('network', 'qualitative', 'notebook', 'publication')",
    )

    # Backfill seed refs for conversations that were already seeded
    # from a publication so the frontend sees a consistent shape.
    op.execute(
        """
        UPDATE conversations
        SET seeded_workspace_kind = 'publication',
            seeded_workspace_id = seeded_from_artifact_id
        WHERE seeded_from_artifact_id IS NOT NULL
          AND seeded_workspace_kind IS NULL
        """
    )

    op.drop_column("conversations", "seeded_workspace_state")


def downgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "seeded_workspace_state",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.drop_constraint(
        "ck_conversations_seeded_workspace_kind",
        "conversations",
        type_="check",
    )
    op.drop_index(
        "ix_conversations_seeded_workspace_id",
        table_name="conversations",
    )
    op.drop_column("conversations", "seeded_workspace_id")
    op.drop_column("conversations", "seeded_workspace_kind")

    op.drop_constraint(
        "ck_network_workspaces_source",
        "network_workspaces",
        type_="check",
    )
    op.drop_index(
        "ix_network_workspaces_mapping_id",
        table_name="network_workspaces",
    )
    op.drop_index(
        "ix_network_workspaces_project_id",
        table_name="network_workspaces",
    )
    op.drop_table("network_workspaces")
