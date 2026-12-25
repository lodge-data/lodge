"""The merge classification and the layered manifest must describe tables as they exist.

Every branch-scoped table has exactly one merge class (layered, relabel at
merge, branch history); a table nobody classified would be silently dropped or
silently promoted by the layered merge. Layered tables keep their branch label
when a branch joins Main, so the manifest also decides which columns drive
promotion and which unique keys a Main insert must adopt instead of
duplicating. A manifest that drifts from the schema would let a Main upsert
create a silent twin of a merged row.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import inspect
from sqlmodel import Session, SQLModel

from backend.core.project_branches.contract import (
    BRANCH_HISTORY_TABLES,
    DERIVED_BRANCH_NAMESPACES,
    LAYERED_TABLES,
    MERGE_IN_PLACE_TABLES,
    NOT_BRANCH_OWNED_TABLES,
    RELABEL_AT_MERGE_TABLES,
)
from backend.core.project_branches.history_tables import REBUILT_ON_MAIN
from backend.models.registry import register_models
from backend.modules.project_branches.merge_annotations import ANNOTATION_TABLES

pytestmark = pytest.mark.integration

_CLASSES = {
    "LAYERED_TABLES": set(LAYERED_TABLES),
    "RELABEL_AT_MERGE_TABLES": set(RELABEL_AT_MERGE_TABLES),
    "BRANCH_HISTORY_TABLES": set(BRANCH_HISTORY_TABLES),
}


def _branch_scoped_tables() -> set[str]:
    register_models()
    return {
        name
        for name, table in SQLModel.metadata.tables.items()
        if ("project_branch_id" in table.c or name in DERIVED_BRANCH_NAMESPACES)
        and not table.info.get("test_only")
        and name not in NOT_BRANCH_OWNED_TABLES
    }


def test_every_branch_scoped_table_has_exactly_one_merge_class() -> None:
    scoped = _branch_scoped_tables()
    classes_of = {
        table: [name for name, members in _CLASSES.items() if table in members]
        for table in scoped | set().union(*_CLASSES.values())
    }

    unclassified = sorted(table for table in scoped if not classes_of[table])
    ambiguous = {table: names for table, names in classes_of.items() if len(names) > 1}
    stale = sorted(table for table, names in classes_of.items() if names and table not in scoped)
    assert not unclassified, f"Classify these branch-scoped tables: {unclassified}"
    assert not ambiguous, f"Tables in more than one merge class: {ambiguous}"
    assert not stale, f"Classified tables that are not branch-scoped: {stale}"


def test_every_class_member_says_why() -> None:
    # A table left behind at merge must say why Main never needs its rows;
    # "history" without a reason can lose identity resolution.
    # Relabelled tables name the merge code that carries
    # them.
    for name, reasons in (
        ("BRANCH_HISTORY_TABLES", BRANCH_HISTORY_TABLES),
        ("RELABEL_AT_MERGE_TABLES", RELABEL_AT_MERGE_TABLES),
    ):
        assert isinstance(reasons, dict), f"{name} must map each table to its reason"
        missing = sorted(table for table, reason in reasons.items() if len(reason.split()) < 4)
        assert not missing, f"{name}: write why for {missing}"
    unnamed = sorted(
        table
        for table, reason in RELABEL_AT_MERGE_TABLES.items()
        if not re.search(r"\((?:merge_|compaction)\w*", reason)
    )
    assert not unnamed, f"name the merge module that carries: {unnamed}"
    assert REBUILT_ON_MAIN <= set(BRANCH_HISTORY_TABLES)


def test_annotation_promotion_relabels_only_relabel_tables() -> None:
    # merge_annotations relabels its tables to Main; a layered table there
    # would bypass membership (test_no_relabel_merge_contract allows it).
    assert set(ANNOTATION_TABLES) <= set(RELABEL_AT_MERGE_TABLES)


def test_membership_merge_subset_is_layered_and_unchanged() -> None:
    # Membership visibility and eviction gate on exactly these tables until the
    # layered merge replaces them.
    assert set(MERGE_IN_PLACE_TABLES) == {
        "ontology_property_values",
        "entity_timeseries_property_refs",
        "entity_tabular_contributions",
        "tabular_relationship_assertions",
        "tabular_relationship_bundles",
    }
    assert all(
        MERGE_IN_PLACE_TABLES[name] is LAYERED_TABLES[name] for name in MERGE_IN_PLACE_TABLES
    )


@pytest.mark.parametrize("table", sorted(LAYERED_TABLES))
def test_layered_targets_are_declared_and_classified(table: str) -> None:
    register_models()
    spec = LAYERED_TABLES[table]
    model_table = SQLModel.metadata.tables[table]
    classified = set().union(*_CLASSES.values())

    assert set(spec.promotion_targets) <= set(model_table.c.keys())
    assert set(spec.target_fks) <= set(model_table.c.keys())
    assert set(spec.target_fks.values()) <= classified, (
        f"{table}: targets outside the merge classes: "
        f"{sorted(set(spec.target_fks.values()) - classified)}"
    )
    for fk in model_table.foreign_keys:
        target = fk.column.table.name
        if target in classified:
            assert spec.target_fks.get(fk.parent.name) == target, (
                f"{table}.{fk.parent.name} references branch-scoped {target}; "
                "declare it in target_fks"
            )


@pytest.mark.parametrize("table", sorted(LAYERED_TABLES))
def test_manifest_matches_schema(db_session: Session, table: str) -> None:
    spec = LAYERED_TABLES[table]
    inspector = inspect(db_session.get_bind())
    columns = {column["name"] for column in inspector.get_columns(table)}

    assert "project_branch_id" in columns
    assert set(spec.promotion_targets) <= columns
    assert set(spec.target_fks) <= columns
    if spec.namespace_column is not None:
        assert spec.namespace_column in columns

    label = spec.namespace_column or "project_branch_id"
    unique_column_sets = (
        [set(index["column_names"]) for index in inspector.get_indexes(table) if index["unique"]]
        + [
            set(constraint["column_names"])
            for constraint in inspector.get_unique_constraints(table)
        ]
        + [set(inspector.get_pk_constraint(table)["constrained_columns"])]
    )
    labelled = {frozenset(key - {label}) for key in unique_column_sets if label in key}
    declared = {frozenset(key) for key in spec.unique_keys}
    assert declared == labelled, (
        f"{table}: declared unique keys {sorted(map(sorted, declared))} differ from the "
        f"schema's labelled unique keys {sorted(map(sorted, labelled))}"
    )
