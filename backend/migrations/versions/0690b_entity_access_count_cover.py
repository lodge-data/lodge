"""Keep entity counts index-only under record access policies."""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    replace_index_concurrently,
)

revision = "0690b"
down_revision = "0690a"
branch_labels = None
depends_on = None

_INDEX = "ix_entities_active_branch_type"
_KEYS = ["project_id", "project_branch_id", "entity_type"]
_INCLUDE = ["tenant_id", "valid_from", "updated_at", "id"]


def _replace(*, governed: bool) -> None:
    includes = [*_INCLUDE, "access_tuple_id"] if governed else _INCLUDE
    replace_index_concurrently(
        op,
        index_name=_INDEX,
        replacement_name=f"{_INDEX}_replacement",
        table_name="entities",
        columns=_KEYS,
        include=includes,
        where=sa.text("archived_at IS NULL"),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        expected_fragments=(
            "using btree (project_id, project_branch_id, entity_type)",
            f"include ({', '.join(includes)})",
            "where (archived_at is null)",
        ),
        unexpected_fragments=() if governed else ("access_tuple_id",),
    )


def upgrade() -> None:
    _replace(governed=True)


def downgrade() -> None:
    _replace(governed=False)
