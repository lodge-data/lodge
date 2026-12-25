"""A mapping's input approval covers its later syncs until the mapping changes.

An approval of a mapping as a grant input was pinned to the one table revision
reviewed when it was granted: `grant_input_source_approval` joined that exact
materialization and compared the whole `{mapping, materialization}` snapshot.
Every scheduled sync creates a new materialization, so after the first refresh
no run of the mapping was admitted and any import that changed a grant input,
such as a `manages` link, was refused by the input guard.

The approval now approves the mapping, at its approved configuration, as a
trusted source. A run is admitted while the mapping row is exactly as approved
(the snapshot's `mapping` part), the mapping is active, the rule is at the
approved version, and the run's own revision (the materialization of the run's
source transaction) belongs to the mapping's table. A changed mapping, a changed
rule or a revoked approval still ends it. The approval keeps the revision that
was reviewed when it was granted, for the record.
"""

from pathlib import Path

from alembic import op

revision = "0797"
down_revision = "0796"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def upgrade() -> None:
    op.execute((_SQL / "0797_mapping_approval_syncs.sql").read_text())


def downgrade() -> None:
    op.execute((_SQL / "0797_mapping_approval_pinned.sql").read_text())
