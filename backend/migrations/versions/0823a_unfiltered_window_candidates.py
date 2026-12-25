"""Allow windowed candidate probes without a categorical filter."""

from __future__ import annotations

import importlib

from alembic import op

revision = "0823a"
down_revision = "0823"
branch_labels = None
depends_on = None


def _allow_empty_values(definition: str) -> str:
    old = "cardinality(p_values) NOT BETWEEN 1 AND 8"
    if definition.count(old) != 1:
        raise RuntimeError("Unexpected window candidate definition")
    return definition.replace(old, "cardinality(p_values) NOT BETWEEN 0 AND 8")


def upgrade() -> None:
    previous = importlib.import_module("backend.migrations.versions.0822_paged_window_candidates")
    op.execute(_allow_empty_values(previous._definition()))
    op.execute(
        _allow_empty_values(
            previous._SYSTEM_FUNCTION.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
        )
    )


def downgrade() -> None:
    previous = importlib.import_module("backend.migrations.versions.0822_paged_window_candidates")
    op.execute(previous._definition())
    op.execute(
        previous._SYSTEM_FUNCTION.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
    )
