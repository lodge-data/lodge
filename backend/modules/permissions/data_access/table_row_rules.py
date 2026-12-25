"""Evaluate exact-table row classification with the ordinary clause semantics."""

from collections.abc import Mapping, Sequence
from typing import Any

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.evaluation import (
    KeyResolver,
    TraversalBudget,
    classify_record,
)
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.tuples import AccessRequirements


def evaluate_table_row_rule(
    rule: ClassificationRule, rows: Sequence[Mapping[str, Any]], resolver: KeyResolver
) -> list[AccessRequirements]:
    """Rows contain raw column names; storage/publishing is owned by the table writer."""
    if rule.target != "table_rows":
        raise ValueError("An exact table row rule is required")
    return [
        classify_record(
            [rule],
            AssetKind.DATATABLE,
            row,
            resolve_keys=resolver,
            related=lambda *_: (),
            budget=TraversalBudget(1),
            operation=None,
        ).record
        for row in rows
    ]
