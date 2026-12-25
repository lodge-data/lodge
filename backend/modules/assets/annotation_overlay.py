"""One annotation row per key when a branch reads Main's rows beside its own.

A branch reads an annotation table (notes, custom field values) as Main's rows
overlaid by its own. When both hold a row for the same key, the branch's row is
the one the branch sees and writes; Main's row is inherited and read-only (a
branch never updates or deletes a Main row). The merge promotes the branch's
row over Main's (``merge_annotations``, policy ``branch``).
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable
from typing import Any, TypeVar

from backend.core.ontology.branch_scope import current_project_branch_id

Row = TypeVar("Row")


def own_first(rows: Iterable[Row], key: Callable[[Row], Hashable]) -> list[Row]:
    """One row per ``key``: the current scope's own row, else the inherited one."""

    scope = current_project_branch_id()
    chosen: dict[Hashable, Row] = {}
    for row in rows:
        current = chosen.get(key(row))
        if current is None or _owner(row) == scope:
            chosen[key(row)] = row
    return list(chosen.values())


def is_own(row: Any) -> bool:
    """Whether the current scope may write ``row`` (its own), not inherit it."""

    return _owner(row) == current_project_branch_id()


def _owner(row: Any) -> Any:
    return getattr(row, "project_branch_id", None)


__all__ = ["is_own", "own_first"]
