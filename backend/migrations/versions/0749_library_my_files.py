"""Give each person an owner-only My files folder with private-by-default items."""

from pathlib import Path

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0749"
down_revision = "0748"
branch_labels = None
depends_on = None

_WORK_KINDS = (
    "'record', 'principal', 'rule_apply', 'rule_remove', 'rule_preview', 'check_access', "
    "'input_approve', 'sharing_apply', 'storage_cleanup', 'source_propagate', 'library_offboard'"
)


def upgrade() -> None:
    # Offboarding work must be accepted, and deduplicated, before the triggers
    # that queue it exist. Each step is idempotent and holds its lock briefly:
    # access_work is validated and indexed without blocking governance writes.
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE public.access_work DROP CONSTRAINT IF EXISTS access_work_kind_check; "
            "ALTER TABLE public.access_work ADD CONSTRAINT access_work_kind_check "
            f"CHECK (kind IN ({_WORK_KINDS})) NOT VALID",
            "ALTER TABLE public.access_work VALIDATE CONSTRAINT access_work_kind_check",
        ],
    )
    ensure_index_concurrently(
        op,
        index_name="ux_access_work_pending_offboard",
        table_name="access_work",
        columns=[sa.text("project_id"), sa.text("(payload->>'user_id')")],
        unique=True,
        where=sa.text("kind = 'library_offboard' AND status = 'queued'"),
        expected_fragments=("project_id", "user_id", "library_offboard"),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        schema="public",
    )
    root = Path(__file__).parents[1] / "sql"
    for name in ("0749_library_my_files.sql", "0749_library_my_files_sharing.sql"):
        op.execute((root / name).read_text())
    execute_with_lock_retries(
        op, ["ALTER TABLE public.asset_folders VALIDATE CONSTRAINT asset_folders_personal_owner"]
    )


def downgrade() -> None:
    raise RuntimeError("Private sharing decisions and their audit evidence must be retained")
