"""Every kind merge can promote is a kind the write guard records.

Merge promotes a branch resource only through a committed ledger entry, and a
ledger entry exists only if the write guard recorded the row (or its service
did explicitly). A promotable kind the guard cannot name is therefore silent
data loss: the branch creates the row, no commit can carry it, and after merge
it stays behind on the branch, hidden from Main. Glossary terms, reports and
operation types were lost this way.
"""

from __future__ import annotations

import pytest

import backend.models.registry  # noqa: F401 -- resolve model FKs before the registry loads
from backend.core.ontology.branch_change_tracking import tracked_kind
from backend.core.project_branches.contract import CONVERSATION_PLANE_TABLES
from backend.core.project_branches.merge_classes import RELABEL_AT_MERGE_TABLES
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.modules.assets.registry import all_kinds
from backend.modules.project_branches.branch_resource_integrity import NAMED_MODELS
from backend.modules.project_branches.merge_resources import _SCOPED_MODELS

pytestmark = pytest.mark.unit


def _promotable_tables() -> set[tuple[str, str]]:
    """``(kind, table)`` for every row model ``promote_change`` promotes."""

    pairs = {(kind, model.__tablename__) for kind, model in _SCOPED_MODELS.items()}
    for module in all_kinds():
        model = module.model_loader()
        if hasattr(model, "project_branch_id") and model.__tablename__ not in (
            CONVERSATION_PLANE_TABLES
        ):
            pairs.add((module.kind.value, model.__tablename__))
    # promote_change resolves this kind to the type definition when the
    # branch row is one, and to the registry's execution record otherwise.
    pairs.add(("ontology_operation", OntologyOperationTypeDefinition.__tablename__))
    return pairs


def test_every_promotable_kind_is_recorded_under_that_kind() -> None:
    untracked = sorted(
        f"{table} -> {kind}"
        for kind, table in _promotable_tables()
        if getattr(tracked_kind(table), "kind", None) != kind
    )
    assert not untracked, (
        "merge can promote these tables but the write guard does not record their "
        f"branch rows under that kind, so no commit can carry them: {untracked}"
    )


def test_every_promotable_kind_is_forkable() -> None:
    missing = sorted({kind for kind, _table in _promotable_tables()} - set(NAMED_MODELS))
    assert not missing, f"promotable kinds missing from NAMED_MODELS: {missing}"


def test_every_per_change_relabel_table_is_tracked() -> None:
    per_change = sorted(
        table
        for table, reason in RELABEL_AT_MERGE_TABLES.items()
        if "promoted per change" in reason
    )
    assert per_change, "RELABEL_AT_MERGE_TABLES no longer names per-change resources"
    untracked = [table for table in per_change if tracked_kind(table) is None]
    assert not untracked, f"per-change merge resources the write guard ignores: {untracked}"
