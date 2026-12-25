"""Architecture contract for atomic entity-resolution run admission."""

from __future__ import annotations

from backend.models.knowledge.identity_resolution import (
    ENTITY_RESOLUTION_ACTIVE_ROOT_UNIQUE_INDEX,
    EntityResolutionRun,
)


def test_active_resolution_root_uniqueness_is_database_enforced() -> None:
    index = next(
        item
        for item in EntityResolutionRun.__table__.indexes
        if item.name == ENTITY_RESOLUTION_ACTIVE_ROOT_UNIQUE_INDEX
    )

    assert index.unique is True
    assert [column.name for column in index.columns] == [
        "project_id",
        "contract_id",
        "project_branch_id",
    ]
    assert index.dialect_options["postgresql"]["nulls_not_distinct"] is True
    predicate = str(index.dialect_options["postgresql"]["where"])
    assert "status IN ('queued', 'running', 'cancelling')" in predicate
    assert "engine <> 'graph_repair'" in predicate
    assert "cycle_run_id" in predicate
