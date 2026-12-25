"""Replay the access fan-out fixes on databases that already ran 0705..0721.

0705's entity-lineage source trigger tested downstream lineage with
``upstream_id IN (target UNION branch copies)``. Correlated to the
transition-table row, Postgres 16 ran that as a filter over every entity edge
in ``asset_edges`` on every contribution write.
The corrected 0705 SQL probes each id by equality.

0721 no longer redefines the protected-input guard, but databases that ran it
still hold its copy, so 0704b's rule fan-out functions are replayed too.

Every statement replayed is idempotent.
"""

from importlib import import_module
from pathlib import Path

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0750a"
down_revision = "0750"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def upgrade() -> None:
    op.execute((_SQL / "0705_entity_lineage_scope.sql").read_text())
    op.execute((_SQL / "0704b_access_rule_fanout.sql").read_text())
    fanout = import_module("backend.migrations.versions.0704b_access_rule_fanout")
    execute_with_lock_retries(op, fanout.rule_scope_steps())


def downgrade() -> None:
    """Nothing to undo: 0704b and 0705 own these definitions."""
