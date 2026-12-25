"""add workspace-local qualitative document paths

Revision ID: 0024
Revises: 0023
Create Date: 2026-04-11 18:20:00.000000

"""

from __future__ import annotations

from collections import defaultdict
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: Union[str, None] = "0023"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _workspace_filename(value: str | None) -> str:
    trimmed = " ".join((value or "").strip().split())
    filename = trimmed or "document"
    for character in ("/", "\\", ":", "*", "?", '"', "<", ">", "|"):
        filename = filename.replace(character, "-")
    filename = filename.strip(" .")
    return filename or "document"


def _with_suffix(filename: str, counter: int) -> str:
    stem, dot, extension = filename.rpartition(".")
    if not stem or not dot:
        return f"{filename}-{counter}"
    return f"{stem}-{counter}.{extension}"


def upgrade() -> None:
    op.add_column(
        "qualitative_workspace_documents",
        sa.Column("workspace_path", sa.String(length=2048), nullable=True),
    )
    op.add_column(
        "qualitative_workspace_documents",
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
    )

    connection = op.get_bind()
    workspace_documents = sa.table(
        "qualitative_workspace_documents",
        sa.column("id", sa.Uuid()),
        sa.column("workspace_id", sa.Uuid()),
        sa.column("document_id", sa.Uuid()),
        sa.column("workspace_path", sa.String(length=2048)),
    )
    documents = sa.table(
        "documents",
        sa.column("id", sa.Uuid()),
        sa.column("title", sa.String(length=1024)),
    )

    rows = connection.execute(
        sa.select(
            workspace_documents.c.id,
            workspace_documents.c.workspace_id,
            documents.c.title,
        )
        .select_from(
            workspace_documents.join(
                documents,
                documents.c.id == workspace_documents.c.document_id,
            )
        )
        .order_by(workspace_documents.c.workspace_id, workspace_documents.c.id)
    ).fetchall()

    used_paths: dict[object, set[str]] = defaultdict(set)
    for row in rows:
        base_path = _workspace_filename(row.title)
        next_path = base_path
        counter = 2
        while next_path in used_paths[row.workspace_id]:
            next_path = _with_suffix(base_path, counter)
            counter += 1
        used_paths[row.workspace_id].add(next_path)
        connection.execute(
            workspace_documents.update()
            .where(workspace_documents.c.id == row.id)
            .values(workspace_path=next_path)
        )

    op.alter_column(
        "qualitative_workspace_documents",
        "workspace_path",
        existing_type=sa.String(length=2048),
        nullable=False,
    )
    op.create_index(
        "ix_qualitative_workspace_documents_workspace_path",
        "qualitative_workspace_documents",
        ["workspace_path"],
    )
    op.create_index(
        "ix_qualitative_workspace_documents_removed_at",
        "qualitative_workspace_documents",
        ["removed_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_qualitative_workspace_documents_removed_at",
        table_name="qualitative_workspace_documents",
    )
    op.drop_index(
        "ix_qualitative_workspace_documents_workspace_path",
        table_name="qualitative_workspace_documents",
    )
    op.drop_column("qualitative_workspace_documents", "removed_at")
    op.drop_column("qualitative_workspace_documents", "workspace_path")
