"""Every kind Main keeps unique by name is name-checked before a merge runs.

A kind left out (models were, against ``uq_model_assets_project_name_active``)
passes readiness and then fails the merge partway through on the index.
"""

from sqlalchemy import UniqueConstraint

from backend.modules.project_branches.branch_resource_integrity import (
    NAME_UNIQUE_MODELS,
    NAMED_MODELS,
)

_NAME_COLUMNS = {"name", "display_name", "title", "term"}


def _unique_name_columns(model) -> set[str]:
    """Name columns a project-and-branch-scoped unique index or constraint covers."""
    table = model.__table__
    keys = [index for index in table.indexes if index.unique] + [
        constraint for constraint in table.constraints if isinstance(constraint, UniqueConstraint)
    ]
    covered: set[str] = set()
    for key in keys:
        columns = {column.name for column in key.columns}
        if {"project_id", "project_branch_id"} <= columns:
            covered |= columns & _NAME_COLUMNS
    return covered


def test_every_kind_main_keeps_unique_by_name_is_checked_by_that_name():
    unchecked = {}
    for kind, (model, _column) in NAMED_MODELS.items():
        checked = NAME_UNIQUE_MODELS.get(kind)
        for column in _unique_name_columns(model):
            if checked is None or checked[1] != column:
                unchecked[kind] = column
    assert unchecked == {}
