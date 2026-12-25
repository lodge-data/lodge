"""The write guard's cascade walk sees every tracked row a delete removes."""

from __future__ import annotations

from sqlmodel import SQLModel

import backend.models  # noqa: F401
from backend.core.ontology.branch_change_tracking import _tracked_cascades, _tracked_tables


def _cascade_edges() -> dict[str, set[str]]:
    edges: dict[str, set[str]] = {}
    for table in SQLModel.metadata.tables.values():
        for foreign_key in table.foreign_keys:
            if (foreign_key.ondelete or "").upper() == "CASCADE":
                edges.setdefault(foreign_key.target_fullname.split(".")[0], set()).add(table.name)
    return edges


def test_datatable_delete_cascade_to_mappings_is_tracked() -> None:
    children = {model.__tablename__ for model, _column in _tracked_cascades()["data_tables"]}

    assert "tabular_ontology_mappings" in children


def test_no_tracked_row_is_cascade_deleted_through_an_untracked_table() -> None:
    """The walk follows tracked-to-tracked edges only; a tracked row reached
    through an untracked table would be deleted with no ledger change."""

    tracked = set(_tracked_tables())
    edges = _cascade_edges()
    hidden: list[str] = []
    for parent in sorted(tracked):
        untracked = [child for child in edges.get(parent, ()) if child not in tracked]
        stack = [(child, [parent, child]) for child in untracked]
        seen = {parent}
        while stack:
            table, path = stack.pop()
            if table in seen:
                continue
            seen.add(table)
            for child in edges.get(table, ()):
                if child in tracked:
                    hidden.append(" -> ".join([*path, child]))
                else:
                    stack.append((child, [*path, child]))

    assert hidden == []
