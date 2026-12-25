"""Retire embedded ``__lodge_policy__`` blocks (revision 0706).

Records that still carry one are refused (see ``access_conversion``), and a
constraint stops any later write from storing one.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.migrations.access_conversion import refuse_legacy_policies

REVISION = "0706"
# (table, carrier predicate served by an existing partial index)
_TARGETS = (
    ("entities", "(t.properties -> '__lodge_policy__') IS NOT NULL"),
    ("entity_relationships", "t.has_policy_carrier"),
)


def constraint_steps(*, validate: bool) -> list[str]:
    """Writes can no longer store a policy block; it is configuration, not data."""
    steps = []
    for table, _ in _TARGETS:
        name = f"ck_{table}_no_legacy_policy"
        if validate:
            steps.append(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")
        else:
            steps.append(
                f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name};\n"
                f"ALTER TABLE {table} ADD CONSTRAINT {name} "
                "CHECK ((properties -> '__lodge_policy__') IS NULL) NOT VALID"
            )
    return steps


def refuse_policy_blocks(engine: Engine) -> None:
    with engine.connect() as connection:
        projects = sorted(
            {
                project
                for table, carrier in _TARGETS
                for project in connection.scalars(
                    text(f"SELECT DISTINCT t.project_id FROM {table} t WHERE {carrier}")
                )
            },
            key=str,
        )
    refuse_legacy_policies(REVISION, "__lodge_policy__ property policies", projects)
