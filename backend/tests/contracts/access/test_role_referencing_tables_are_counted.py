"""Every table that references a role must be counted before the role is deleted.

``delete_role`` refuses while grants point at a role, and it decides that from
:func:`grant_count`. The FK is ``ON DELETE RESTRICT``, so a table missing from
that count does not lose data -- the database still refuses. What it loses is the
error: an IntegrityError surfacing as a 500 instead of the count an operator can
act on, from a guard that reads as complete.

This is not hypothetical. ``grant_count`` counted only ``tenant_role_grants``
until the four project grant tables moved off their role STRING onto ``role_id``,
and its own docstring named that migration as the moment it had to learn about
them. A hand-maintained list is exactly the shape that falls behind, so this
derives the true set from the mapped models and compares.
"""

from __future__ import annotations

import pytest
from sqlmodel import SQLModel

from backend.modules.permissions.role_deletion import _ROLE_REFERENCING_MODELS

pytestmark = pytest.mark.contract


def _models_with_a_role_fk() -> set[str]:
    """Every mapped table carrying an FK to ``role_definitions``.

    Read off the FK rather than off a column NAME: a table referencing a role
    under any column name still strands a grant, and matching on ``role_id``
    would miss it while looking thorough.
    """
    found: set[str] = set()
    for table in SQLModel.metadata.tables.values():
        for fk in table.foreign_keys:
            if fk.column.table.name == "role_definitions":
                found.add(table.name)
    return found


def test_every_role_referencing_table_is_counted() -> None:
    counted = {model.__tablename__ for model in _ROLE_REFERENCING_MODELS}
    referencing = _models_with_a_role_fk()

    missing = referencing - counted
    assert not missing, (
        "These tables reference role_definitions but grant_count() does not "
        f"count them, so delete_role would pass its guard and let the FK raise: "
        f"{sorted(missing)}. Add them to _ROLE_REFERENCING_MODELS."
    )

    stale = counted - referencing
    assert not stale, (
        "These are counted but no longer reference role_definitions, so the "
        f"count is measuring something that cannot block a delete: {sorted(stale)}"
    )


def test_the_four_project_grant_tables_are_among_them() -> None:
    """Pins the specific regression this contract was written for.

    If the derivation above ever silently returned an empty set -- a metadata
    import that did not register the models, say -- the first test would pass
    vacuously with nothing counted and nothing referencing.
    """
    counted = {model.__tablename__ for model in _ROLE_REFERENCING_MODELS}
    for table in (
        "tenant_role_grants",
        "project_members",
        "project_group_members",
        "asset_permissions",
        "access_requests",
    ):
        assert table in counted, f"{table} is not counted by grant_count()"
