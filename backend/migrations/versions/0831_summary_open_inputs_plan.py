"""Let the open-summary proof use indexes before enumerating access tuples.

Inlining this side-effect-free CTE preserves the predicate and its security
context while allowing PostgreSQL to start from protected input rows rather
than materializing every governed tuple for every read.
"""

from alembic import op

revision = "0831"
down_revision = "0830"
branch_labels = None
depends_on = None


def _replace(old: str, new: str) -> None:
    connection = op.get_bind()
    definition = connection.exec_driver_sql(
        "SELECT pg_get_functiondef('public.lodge_summary_inputs_open(uuid)'::regprocedure)"
    ).scalar_one()
    if definition.count(old) != 1:
        raise RuntimeError("Unexpected open-summary proof definition; refusing to change it")
    connection.exec_driver_sql(definition.replace(old, new))


def upgrade() -> None:
    _replace("WITH tuples AS MATERIALIZED", "WITH tuples AS NOT MATERIALIZED")


def downgrade() -> None:
    _replace("WITH tuples AS NOT MATERIALIZED", "WITH tuples AS MATERIALIZED")
