"""Match untenanted rows to the caller's projects with an InitPlan array, not ``IN``.

Migration 0635 policed project tables with ``project_id IN (SELECT ... FROM
projects ...)``. The planner turns that into a hashed SubPlan and charges
building its hash on every rescan of the policed scan, although the executor
builds it once. A join's parameterized index probe therefore looked as costly
as one projects scan per outer row and lost to a merge or hash join reading the
whole table: the layered merge's batch updates (entity_identifier_claims,
ontology_property_provenance, entity_tabular_contributions and more) stopped
probing by id under the runtime role.

``project_id = ANY (ARRAY(SELECT ...))`` admits exactly the same rows (a NULL
or unlisted project matches neither form) and is an InitPlan, evaluated once
per statement and charged once, so the probe keeps its index condition. Only
project tables carry the clause, and only their policies are replaced: each
table's drop and create run in one short transaction, so it is never
unpoliced.

Both forms are frozen here, so a later edit to ``tenant_policies`` makes the
downgrade fail loudly instead of restoring something else.
"""

from __future__ import annotations

from alembic import op

from backend.core.db.tenant_policies import install_statements, policed, tenant_tables
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0637"
down_revision = "0636"
branch_labels = None
depends_on = None

_CALLER_PROJECTS = (
    "SELECT owned.id FROM projects owned WHERE owned.tenant_id = "
    "(SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) "
    "OR owned.tenant_id IS NULL"
)
_INITPLAN_MATCH = f"project_id = ANY (ARRAY({_CALLER_PROJECTS}))"
_HASHED_SUBPLAN_MATCH = f"project_id IN ({_CALLER_PROJECTS})"


def _policy_steps() -> list[str]:
    """Each project table's policy drop and create statements, as one step."""

    tables = policed(tenant_tables(op.get_bind()))
    return [
        ";\n".join(
            statement
            for statement in install_statements(table)
            if statement.startswith(("DROP POLICY", "CREATE POLICY"))
        )
        for table in tables
        if table.kind == "project"
    ]


def upgrade() -> None:
    execute_with_lock_retries(op, _policy_steps())


def downgrade() -> None:
    steps = _policy_steps()
    drifted = [step for step in steps if _INITPLAN_MATCH not in step]
    if drifted:
        raise RuntimeError(f"project policies without the frozen project match: {drifted}")
    execute_with_lock_retries(
        op, [step.replace(_INITPLAN_MATCH, _HASHED_SUBPLAN_MATCH) for step in steps]
    )
