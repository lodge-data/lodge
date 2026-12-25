"""add qualitative workspace folders

Revision ID: 0025
Revises: 0024
Create Date: 2026-04-11 21:30:00.000000

"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: Union[str, None] = "0024"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _path_ancestors(path: str) -> list[str]:
    segments = [segment for segment in (path or "").split("/") if segment]
    return ["/".join(segments[: index + 1]) for index in range(len(segments))]


def upgrade() -> None:
    op.create_table(
        "qualitative_workspace_folders",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("path", sa.String(length=2048), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["qualitative_workspaces.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "path",
            name="uq_qualitative_workspace_folder_path",
        ),
    )
    op.create_index(
        "ix_qualitative_workspace_folders_workspace_id",
        "qualitative_workspace_folders",
        ["workspace_id"],
    )
    op.create_index(
        "ix_qualitative_workspace_folders_path",
        "qualitative_workspace_folders",
        ["path"],
    )

    connection = op.get_bind()
    workspace_documents = sa.table(
        "qualitative_workspace_documents",
        sa.column("workspace_id", sa.Uuid()),
        sa.column("workspace_path", sa.String(length=2048)),
    )
    workspace_folders = sa.table(
        "qualitative_workspace_folders",
        sa.column("id", sa.Uuid()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
        sa.column("workspace_id", sa.Uuid()),
        sa.column("path", sa.String(length=2048)),
    )

    rows = connection.execute(
        sa.select(
            workspace_documents.c.workspace_id,
            workspace_documents.c.workspace_path,
        )
    ).fetchall()

    import uuid

    now = datetime.now(timezone.utc)
    by_workspace: dict[object, set[str]] = defaultdict(set)
    for row in rows:
        workspace_path = row.workspace_path or ""
        parent = workspace_path.rsplit("/", 1)[0] if "/" in workspace_path else ""
        for folder_path in _path_ancestors(parent):
            if not folder_path or folder_path in by_workspace[row.workspace_id]:
                continue
            by_workspace[row.workspace_id].add(folder_path)
            connection.execute(
                workspace_folders.insert().values(
                    id=uuid.uuid4(),
                    created_at=now,
                    updated_at=now,
                    workspace_id=row.workspace_id,
                    path=folder_path,
                )
            )


def downgrade() -> None:
    op.drop_index(
        "ix_qualitative_workspace_folders_path",
        table_name="qualitative_workspace_folders",
    )
    op.drop_index(
        "ix_qualitative_workspace_folders_workspace_id",
        table_name="qualitative_workspace_folders",
    )
    op.drop_table("qualitative_workspace_folders")
