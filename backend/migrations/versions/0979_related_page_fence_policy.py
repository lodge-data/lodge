"""Share related pages again after the refresh barrier was dropped.

``lodge_open_related_entity_page_fence`` shares a cached related page only while
the read policies of ``tabular_relationship_bundles`` are exactly the reviewed
ones, compared by digest. 0888 dropped ``lodge_access_refresh_barrier`` from that
table, so the digest from 0835 stopped matching and no page was shared since.

The new digest covers the same policies without the barrier; putting the barrier
back reproduces the old digest. The fence itself is unchanged: it still refuses
while any bundle of the project is unresolved or carries a requirement.

Revision ID: 0979_related_page_fence_policy
Revises: 0978_entity_name_candidates
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, apply

revision = "0979_related_page_fence_policy"
down_revision = "0978_entity_name_candidates"
branch_labels = None
depends_on = None

_FENCE = "public.lodge_open_related_entity_page_fence(uuid)"
_WITH_BARRIER = "3d0e7a959485503eea3e9003ae42f66cbc25c8e5880e541524151d0585c95939"
_WITHOUT_BARRIER = "7d7805116d9ea1ee91ac5b0cd89bc37641c316f308b5d866c80e7d5650f7c3e1"


def _replace_digest(old: str, new: str) -> None:
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"), {"name": _FENCE}
    )
    op.execute(apply(_FENCE, definition, (Edit(old, new),)))


def upgrade() -> None:
    _replace_digest(_WITH_BARRIER, _WITHOUT_BARRIER)


def downgrade() -> None:
    _replace_digest(_WITHOUT_BARRIER, _WITH_BARRIER)
