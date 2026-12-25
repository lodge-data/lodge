"""Repair budgets reject invalid or exhausted accounting before a write."""

import pytest

from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_pack import (
    TimelinePackBudget,
)


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_matrices", True),
        ("max_matrices", 4001),
        ("max_cells", 128_000_001),
        ("matrices", -1),
        ("matrices", True),
        ("cells", -1),
        ("cells", False),
    ],
)
def test_invalid_budget_cannot_reserve(field, value):
    budget = TimelinePackBudget(1, 3)
    setattr(budget, field, value)
    with pytest.raises(ValueError, match="budget"):
        budget.reserve(3)


@pytest.mark.parametrize("matrices,cells", [(1, 6), (2, 3)])
def test_each_budget_independently_stops_second_write(matrices, cells):
    budget = TimelinePackBudget(matrices, cells)
    budget.reserve(3)
    with pytest.raises(ValueError, match="budget"):
        budget.reserve(3)
    assert (budget.matrices, budget.cells) == (1, 3)
