"""Give hosted-app reads of linked projects a version, so they can be cached.

A project with cross-project links had no read version (0907): every read of an
app on it was computed again for every viewer and every request. The version is
now taken over every project the links reach.

Revision ID: 0983_linked_project_read_fence
Revises: 0982_public_app_subdomain_slug
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0983_linked_project_read_fence"
down_revision = "0982_public_app_subdomain_slug"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"
_FENCE_START = "CREATE OR REPLACE FUNCTION public.lodge_public_app_read_fence("
_FENCE_END = "-- Replace a busy project's rows"


def upgrade() -> None:
    op.execute((_SQL / "0983_linked_project_read_fence.sql").read_text())


def downgrade() -> None:
    created = (_SQL / "0907_public_app_read_inputs.sql").read_text()
    op.execute(_FENCE_START + created.split(_FENCE_START, 1)[1].split(_FENCE_END, 1)[0])
    op.execute("DROP FUNCTION IF EXISTS lodge_private.linked_projects(uuid)")
