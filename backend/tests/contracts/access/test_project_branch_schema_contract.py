"""Sacred database-schema boundaries for project branches."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import CheckConstraint, MetaData, Table
from sqlmodel import SQLModel

from backend.core.ontology.branch_scope import (
    BranchScopeViolation,
    _assert_project_mutation_has_branch_namespace,
)
from backend.core.project_branches.contract import (
    BRANCH_CONTROL_PROJECT_TABLES,
    BRANCH_SCOPED_POLYMORPHIC_ASSET_TABLES,
    BRANCH_SCOPED_PROJECT_CHILD_TABLES,
    DERIVED_BRANCH_NAMESPACES,
    GLOBAL_BRANCH_UNIQUE_KEYS,
    MAIN_ONLY_POLYMORPHIC_ASSET_TABLES,
    MAIN_ONLY_PROJECT_CHILD_TABLES,
    MAIN_ONLY_PROJECT_TABLES,
    SELF_WRITABLE_MAIN_ONLY_TABLES,
)
from backend.models.registry import register_models
from backend.modules.project_branches.merge_annotations import ANNOTATION_TABLES

pytestmark = pytest.mark.contract


def test_every_project_owned_table_has_branch_storage_or_reviewed_main_only_policy(
    owner_engine,
) -> None:
    register_models()
    unscoped = {
        table.name
        for table in SQLModel.metadata.tables.values()
        if "project_id" in table.c
        and not {
            "project_branch_id",
            "project_branch_id",
        }.intersection(table.c.keys())
    }
    # Compatible preparation creates this native control table before its feature ORM ships.
    preferences = Table(
        "ontology_studio_views", MetaData(), schema="public", autoload_with=owner_engine
    )
    assert {"project_id", "tenant_id", "user_id", "branch_id"} <= set(preferences.c.keys())
    assert "project_branch_id" not in preferences.c
    unscoped.add(preferences.name)
    classified = set(MAIN_ONLY_PROJECT_TABLES) | set(BRANCH_CONTROL_PROJECT_TABLES)
    assert unscoped == classified, (
        "Project-owned tables must add branch storage or a reviewed Main-only "
        f"or branch-control policy. Missing policy: {sorted(unscoped - classified)}; "
        f"stale policy: {sorted(classified - unscoped)}"
    )


def test_project_owned_child_tables_have_branch_storage_or_reviewed_main_only_policy() -> None:
    register_models()
    tables = SQLModel.metadata.tables

    def reaches_project(table_name: str, visited: frozenset[str] = frozenset()) -> bool:
        if table_name in visited:
            return False
        table = tables[table_name]
        if "project_id" in table.c:
            return True
        next_visited = visited | {table_name}
        return any(
            reaches_project(foreign_key.column.table.name, next_visited)
            for column in table.c
            for foreign_key in column.foreign_keys
        )

    unscoped_children = {
        table.name
        for table in tables.values()
        if "project_id" not in table.c
        and reaches_project(table.name)
        and not {
            "project_branch_id",
            "project_branch_id",
        }.intersection(table.c.keys())
    }
    classified_children = set(MAIN_ONLY_PROJECT_CHILD_TABLES) | set(
        BRANCH_SCOPED_PROJECT_CHILD_TABLES
    )
    assert unscoped_children == classified_children, (
        "Project-owned child tables must add branch storage or a reviewed "
        f"Main-only policy. Missing: "
        f"{sorted(unscoped_children - classified_children)}; "
        f"stale: {sorted(classified_children - unscoped_children)}"
    )
    for table_name in BRANCH_SCOPED_PROJECT_CHILD_TABLES:
        parents = {
            "asset_edge_snapshots": {"asset_edges"},
            "computed_value_inputs": {"ontology_operation_runs", "managed_pipeline_runs"},
            "entity_timeseries_cache_generations": {"entities", "tabular_ontology_mappings"},
            "data_table_identity_file_positions": {"data_table_identity_file_indexes"},
            "entity_timeseries_cache": {
                "entity_timeseries_property_refs",
                "entity_timeseries_source_refs",
            },
            "entity_timeseries_source_cache": {"entity_timeseries_source_refs"},
            "entity_timeseries_cache_reuse": {
                "entity_timeseries_source_refs",
                "tabular_ontology_materialization_runs",
            },
        }.get(table_name, {"tabular_ontology_materialization_runs"})
        actual_parents = {
            foreign_key.column.table.name
            for column in tables[table_name].c
            for foreign_key in column.foreign_keys
        }
        assert parents <= actual_parents, (
            f"{table_name} must inherit branch scope from {sorted(parents)}"
        )


def test_polymorphic_asset_tables_have_an_exact_branch_policy() -> None:
    register_models()
    tables = SQLModel.metadata.tables
    discovered = {
        table.name
        for table in tables.values()
        if {"asset_kind", "asset_id"} <= set(table.c.keys()) and "project_id" not in table.c
    }
    classified = set(BRANCH_SCOPED_POLYMORPHIC_ASSET_TABLES) | set(
        MAIN_ONLY_POLYMORPHIC_ASSET_TABLES
    )
    assert discovered == classified
    for table_name in BRANCH_SCOPED_POLYMORPHIC_ASSET_TABLES:
        assert "project_branch_id" in tables[table_name].c
    for table_name in MAIN_ONLY_POLYMORPHIC_ASSET_TABLES:
        model = next(
            mapper.class_
            for mapper in SQLModel._sa_registry.mappers
            if getattr(mapper.class_, "__tablename__", None) == table_name
        )
        assert getattr(model, "__branch_main_only__", False) is True


def test_every_branch_scoped_polymorphic_child_is_promoted_by_merge() -> None:
    # Versions are renumbered and glossary links follow their term
    # (merge_children); every other polymorphic child is promoted by either id
    # of its asset (merge_annotations).
    merged_tables = {"asset_versions", "asset_glossary_terms"} | {
        table for table, spec in ANNOTATION_TABLES.items() if spec.kind_column is not None
    }
    assert set(BRANCH_SCOPED_POLYMORPHIC_ASSET_TABLES) <= merged_tables


def _certified_derived_branch_namespace(table: Table) -> str | None:
    column_name = DERIVED_BRANCH_NAMESPACES.get(table.name)
    if column_name is None:
        return None
    assert column_name in table.c
    column = table.c[column_name]
    assert column.nullable is False
    assert column.type.python_type is uuid.UUID
    assert "project_branch_id" in table.c
    assert table.c.project_branch_id.type.python_type is uuid.UUID
    expected = (
        f"{column_name} = coalesce(project_branch_id, '00000000-0000-0000-0000-000000000000'::uuid)"
    )
    assert any(
        isinstance(constraint, CheckConstraint)
        and " ".join(str(constraint.sqltext).split()) == expected
        and not constraint.deferrable
        and not constraint.dialect_options["postgresql"].get("not_valid", False)
        for constraint in table.constraints
    ), f"{table.name} must enforce its exact derived branch namespace"
    return column_name


@pytest.mark.parametrize("mutation", ["missing", "wrong_branch", "nullable", "not_valid"])
def test_derived_namespace_rejects_missing_or_weakened_proof(
    mutation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_models()
    for table_name, column_name in DERIVED_BRANCH_NAMESPACES.items():
        table = SQLModel.metadata.tables[table_name].to_metadata(MetaData())
        proof = next(
            constraint
            for constraint in table.constraints
            if isinstance(constraint, CheckConstraint)
            and str(constraint.sqltext).startswith(f"{column_name} = coalesce(")
        )
        if mutation == "missing":
            table.constraints.remove(proof)
        elif mutation == "wrong_branch":
            table.constraints.remove(proof)
            table.append_constraint(CheckConstraint(f"{column_name} = {column_name}"))
        elif mutation == "nullable":
            table.c[column_name].nullable = True
        else:
            proof.dialect_options["postgresql"]["not_valid"] = True
        with monkeypatch.context() as patch:
            patch.setattr(
                SQLModel,
                "metadata",
                SimpleNamespace(tables={**SQLModel.metadata.tables, table_name: table}),
            )
            with pytest.raises(AssertionError):
                test_branch_scoped_unique_keys_include_the_branch_namespace()


def test_branch_scoped_unique_keys_include_the_branch_namespace() -> None:
    register_models()
    assert set(DERIVED_BRANCH_NAMESPACES) <= set(SQLModel.metadata.tables)
    derived_namespaces = {
        name: _certified_derived_branch_namespace(SQLModel.metadata.tables[name])
        for name in DERIVED_BRANCH_NAMESPACES
    }
    global_keys: set[tuple[str, frozenset[str]]] = set()
    violations: list[str] = []
    for table in SQLModel.metadata.tables.values():
        if "project_branch_id" not in table.c:
            continue
        derived_namespace = derived_namespaces.get(table.name)
        unique_items = [
            constraint
            for constraint in table.constraints
            if constraint.__class__.__name__ == "UniqueConstraint"
        ]
        unique_items.extend(index for index in table.indexes if index.unique)
        for item in unique_items:
            columns = frozenset(column.name for column in item.columns)
            if "project_branch_id" in columns or derived_namespace in columns:
                continue
            key = (table.name, columns)
            if key in GLOBAL_BRANCH_UNIQUE_KEYS:
                global_keys.add(key)
            else:
                violations.append(f"{table.name}.{item.name}: {sorted(columns)}")

    assert not violations, (
        "Branch-scoped unique keys must include project_branch_id:\n" + "\n".join(violations)
    )
    assert global_keys == set(GLOBAL_BRANCH_UNIQUE_KEYS)
    assert all(reason.strip() for reason in GLOBAL_BRANCH_UNIQUE_KEYS.values())


def test_reviewed_global_unique_keys_have_structural_namespace_proof() -> None:
    """Global exceptions must derive identity from a branch-owned namespace."""

    register_models()
    provenance = SQLModel.metadata.tables["ontology_property_provenance"]
    contribution = SQLModel.metadata.tables["entity_tabular_contributions"]
    assert "project_branch_id" in contribution.c
    assert contribution.primary_key.columns.keys() == ["id"]
    assert any(
        foreign_key.column.table.name == "entity_tabular_contributions"
        for column in provenance.c
        for foreign_key in column.foreign_keys
        if column.name == "entity_tabular_contribution_id"
    )


def test_main_only_project_tables_fail_closed_inside_a_branch() -> None:
    scope = uuid.uuid4()
    for table_name in MAIN_ONLY_PROJECT_TABLES:
        row = SimpleNamespace(
            __tablename__=table_name,
            id=uuid.uuid4(),
            project_id=uuid.uuid4(),
        )
        with pytest.raises(BranchScopeViolation, match="branch write was rejected"):
            _assert_project_mutation_has_branch_namespace(row, scope, operation="update")

    for table_name in BRANCH_CONTROL_PROJECT_TABLES:
        selected = SimpleNamespace(
            __tablename__=table_name,
            id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            branch_id=scope,
        )
        _assert_project_mutation_has_branch_namespace(selected, scope, operation="update")
        selected.branch_id = uuid.uuid4()
        with pytest.raises(BranchScopeViolation, match="outside selected branch"):
            _assert_project_mutation_has_branch_namespace(selected, scope, operation="update")

    for table_name in (
        *MAIN_ONLY_PROJECT_CHILD_TABLES,
        *MAIN_ONLY_POLYMORPHIC_ASSET_TABLES,
    ):
        row = SimpleNamespace(
            __tablename__=table_name,
            __branch_main_only__=True,
            id=uuid.uuid4(),
        )
        with pytest.raises(BranchScopeViolation, match="Main-only"):
            _assert_project_mutation_has_branch_namespace(row, scope, operation="update")


def test_self_writable_main_only_tables_allow_only_the_checked_out_row() -> None:
    """``git merge`` runs from the branch, so requesting one must not fail closed.

    Enumerates the manifest: a table added to SELF_WRITABLE_MAIN_ONLY_TABLES is
    covered here automatically, and the three narrowings that make it safe are
    asserted for each.
    """

    assert set(SELF_WRITABLE_MAIN_ONLY_TABLES) <= set(MAIN_ONLY_PROJECT_TABLES)
    # The allowlist is the security boundary: these rows carry the scope
    # columns, so a table declared here must never permit writing them.
    for columns in SELF_WRITABLE_MAIN_ONLY_TABLES.values():
        assert columns
        assert not columns & {"id", "tenant_id", "project_id"}

    scope = uuid.uuid4()
    for table_name in SELF_WRITABLE_MAIN_ONLY_TABLES:
        checked_out = SimpleNamespace(
            __tablename__=table_name,
            id=scope,
            project_id=uuid.uuid4(),
        )
        _assert_project_mutation_has_branch_namespace(checked_out, scope, operation="update")

        for operation in ("insert", "delete"):
            with pytest.raises(BranchScopeViolation, match=f"Main-only {table_name}"):
                _assert_project_mutation_has_branch_namespace(
                    checked_out, scope, operation=operation
                )

        other = SimpleNamespace(
            __tablename__=table_name,
            id=uuid.uuid4(),
            project_id=uuid.uuid4(),
        )
        with pytest.raises(BranchScopeViolation, match=f"Main-only {table_name}"):
            _assert_project_mutation_has_branch_namespace(other, scope, operation="update")
