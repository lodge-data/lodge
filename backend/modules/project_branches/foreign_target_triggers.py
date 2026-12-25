"""Which columns the foreign-target registry covers, and installing its triggers.

The covered columns are the entity and relationship promotion targets of the
layered tables in ``core/project_branches/merge_classes.py``, whose contract test
checks them against model metadata. The trigger DDL is frozen in
``backend/migrations/foreign_target_triggers.py``; migrations install their
own snapshot of the columns through it. :func:`uncovered_tables` compares the
derived columns with the triggers a database actually has, and tests built
with ``create_all`` call :func:`install_foreign_target_triggers`.
"""

from __future__ import annotations

from functools import cache

from sqlalchemy import text
from sqlmodel import Session

from backend.core.project_branches.merge_classes import LAYERED_TABLES
from backend.migrations.foreign_target_triggers import (
    REGISTRY_TABLE,
    TARGET_TABLES,
    TRIGGER_PREFIX,
    ForeignTargetColumn,
    families,
)
from backend.migrations.generated_triggers import (
    drop_statements,
    install_statements,
    installed_trigger_tables,
)


@cache
def derived_foreign_target_columns() -> tuple[ForeignTargetColumn, ...]:
    """Every covered ``(table, column, kind)``, from the layered-table contract.

    A layered fact is promoted by its target, so a promotion target that
    references an entity or relationship is a fact on that target. Entities
    and relationships are resources themselves: an edge on Main endpoints is
    its normal shape, not a fact on them.
    """

    kinds = {table: kind for kind, table in TARGET_TABLES.items()}
    return tuple(
        sorted(
            ForeignTargetColumn(table, column, kinds[spec.target_fks[column]])
            for table, spec in LAYERED_TABLES.items()
            if table not in kinds
            for column in spec.promotion_targets
            if spec.target_fks.get(column) in kinds
        )
    )


def uncovered_tables(session: Session) -> dict[str, frozenset[str]]:
    """Covered tables whose installed triggers differ from the generated set.

    Empty when the database has every trigger the current metadata calls for.
    """

    expected = {
        family.table: frozenset(name for name, _clause in family.triggers)
        for family in families(derived_foreign_target_columns())
    }
    installed = installed_trigger_tables(session.connection(), TRIGGER_PREFIX)
    return {
        table: names - installed.get(table, frozenset())
        for table, names in expected.items()
        if not names <= installed.get(table, frozenset())
    }


def install_foreign_target_triggers(session: Session) -> None:
    """Install the triggers on a ``create_all`` schema (tests, scratch databases)."""

    for statement in install_statements(families(derived_foreign_target_columns())):
        session.exec(text(statement))  # type: ignore[call-overload]


def uninstall_foreign_target_triggers(session: Session) -> None:
    for statement in drop_statements(families(derived_foreign_target_columns())):
        session.exec(text(statement))  # type: ignore[call-overload]


__all__ = [
    "REGISTRY_TABLE",
    "ForeignTargetColumn",
    "derived_foreign_target_columns",
    "install_foreign_target_triggers",
    "uncovered_tables",
    "uninstall_foreign_target_triggers",
]
