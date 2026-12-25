"""Sacred isolation boundaries for non-ORM project state."""

from __future__ import annotations

import ast
import importlib
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlmodel import SQLModel

from backend.api.research.run_manager import (
    _active_key as run_active_key,
)
from backend.api.research.run_manager import (
    _cancel_key as run_cancel_key,
)
from backend.api.research.run_manager import (
    _stream_key as run_stream_key,
)
from backend.core.agent.approvals import _conversation_key as approval_conversation_key
from backend.core.agent.steering import _active_key as steering_active_key
from backend.core.connectors.jobs.dispatch import connector_lock_key
from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.core.project_branches.contract import MAIN_ONLY_PROJECT_TABLES
from backend.core.project_branches.namespace import (
    BRANCH_NAMESPACE_FIELD,
    MAIN_BRANCH_NAMESPACE,
    assert_main_branch_external_mutation,
    branch_owned_physical_id,
    current_project_branch_namespace,
    visible_project_branch_namespaces,
)
from backend.core.sandbox.egress import _allow_key as egress_allow_key
from backend.core.tables.transactions.common import _assert_datatable_write_scope
from backend.core.wopi.locks import _key as wopi_lock_key
from backend.models.registry import register_models
from backend.modules.managed_pipelines.dispatch.trigger_helpers import (
    _stream_definition_dispatch_lock_key,
)
from backend.modules.presence.service import _key as presence_key
from backend.modules.search import SearchFilters, build_query_body
from backend.tests.contracts.access.project_branch_redis_inventory import (
    BRANCH_OWNED_BUILDERS,
    REVIEWED_GLOBAL_BUILDERS,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
PROJECT_STORAGE_COLUMN_MARKERS = (
    "artifact_key",
    "blob_key",
    "object_key",
    "parquet_key",
    "storage_key",
)


def _storage_reference_columns(table) -> set[str]:
    return {
        column.name
        for column in table.c
        if any(marker in column.name for marker in PROJECT_STORAGE_COLUMN_MARKERS)
    }


def _has_branch_scoped_parent(table, visited: set[str] | None = None) -> bool:
    visited = set(visited or ())
    if table.name in visited:
        return False
    visited.add(table.name)
    if "project_branch_id" in table.c:
        return True
    if "project_id" in table.c and table.name in MAIN_ONLY_PROJECT_TABLES:
        return True
    return any(
        _has_branch_scoped_parent(foreign_key.column.table, visited)
        for column in table.c
        for foreign_key in column.foreign_keys
    )


def _has_project_ownership_path(table, visited: set[str] | None = None) -> bool:
    visited = set(visited or ())
    if table.name in visited:
        return False
    visited.add(table.name)
    if "project_id" in table.c:
        return True
    return any(
        _has_project_ownership_path(foreign_key.column.table, visited)
        for column in table.c
        for foreign_key in column.foreign_keys
    )


def test_every_project_storage_reference_has_a_branch_scoped_ownership_path() -> None:
    """Blob/Parquet/checkpoint references cannot exist outside a scoped tree."""

    register_models()
    violations = []
    for table in SQLModel.metadata.tables.values():
        references = _storage_reference_columns(table)
        if not references or not _has_project_ownership_path(table):
            continue
        if not _has_branch_scoped_parent(table):
            violations.append(f"{table.name}: {sorted(references)}")
    assert not violations, (
        "External project storage references require a branch-scoped owning "
        "row or parent FK:\n" + "\n".join(sorted(violations))
    )


def test_child_storage_migration_backfills_every_new_scope_from_its_parent() -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0394_branch_scoped_child_storage"
    )
    backfilled_children = {row[0] for row in migration._PARENT_SCOPE_BACKFILLS}
    backfilled_children.update(migration._POLYMORPHIC_SCOPE_BACKFILLS)
    assert backfilled_children == set(migration._TABLES)
    for child, child_key, parent, parent_key, parent_scope in migration._PARENT_SCOPE_BACKFILLS:
        assert all(
            value and value.replace("_", "").isalnum()
            for value in (child, child_key, parent, parent_key, parent_scope)
        )
        assert parent_scope in {"simulation_environment_id", "project_branch_id"}


def test_external_namespace_is_exact_for_main_and_overlay_for_one_branch() -> None:
    branch_id = uuid.uuid4()
    assert current_project_branch_namespace() == MAIN_BRANCH_NAMESPACE
    assert visible_project_branch_namespaces() == (MAIN_BRANCH_NAMESPACE,)
    assert branch_owned_physical_id("asset") == "main:asset"

    with selected_branch_scope(branch_id):
        assert current_project_branch_namespace() == str(branch_id)
        assert visible_project_branch_namespaces() == (
            MAIN_BRANCH_NAMESPACE,
            str(branch_id),
        )
        assert branch_owned_physical_id("asset") == f"{branch_id}:asset"


def test_mutable_redis_keys_follow_their_ownership_boundary() -> None:
    branch_a = uuid.uuid4()
    branch_b = uuid.uuid4()
    asset_id = uuid.uuid4()
    conversation_id = uuid.uuid4()

    def conversation_keys() -> tuple[str, ...]:
        return (
            approval_conversation_key(conversation_id),
            steering_active_key(conversation_id),
            egress_allow_key(str(conversation_id)),
            run_stream_key(conversation_id),
            run_active_key(conversation_id),
            run_cancel_key(conversation_id),
        )

    def branch_asset_keys() -> tuple[str, ...]:
        return (
            connector_lock_key(asset_id),
            _stream_definition_dispatch_lock_key(asset_id),
            presence_key("document", asset_id),
            wopi_lock_key(str(asset_id)),
        )

    main_conversation_keys = conversation_keys()
    main_asset_keys = branch_asset_keys()
    with selected_branch_scope(branch_a):
        branch_a_conversation_keys = conversation_keys()
        branch_a_asset_keys = branch_asset_keys()
    with selected_branch_scope(branch_b):
        branch_b_conversation_keys = conversation_keys()
        branch_b_asset_keys = branch_asset_keys()

    assert main_conversation_keys == branch_a_conversation_keys == branch_b_conversation_keys
    for main_key, branch_a_key, branch_b_key in zip(
        main_asset_keys,
        branch_a_asset_keys,
        branch_b_asset_keys,
        strict=True,
    ):
        assert len({main_key, branch_a_key, branch_b_key}) == 3
        assert ":main:" in main_key


def test_mutable_redis_asset_key_builders_use_the_central_branch_boundary() -> None:
    """New asset-derived cache state cannot quietly reintroduce shared keys."""

    discovered: set[tuple[str, str]] = set()
    for path in (REPO_ROOT / "backend").rglob("*.py"):
        relative_path = str(path.relative_to(REPO_ROOT))
        if "backend/tests/" in relative_path:
            continue
        source = path.read_text()
        if "redis" not in source.lower():
            continue
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            returns_key = any(
                isinstance(child, ast.Return)
                and (
                    isinstance(child.value, ast.JoinedStr)
                    or (
                        isinstance(child.value, ast.Call)
                        and isinstance(child.value.func, ast.Name)
                        and child.value.func.id
                        in {"branch_mutable_key", "conversation_runtime_key"}
                    )
                )
                for child in ast.walk(node)
            )
            if returns_key and ("key" in node.name or node.name in {"_active_key"}):
                discovered.add((relative_path, node.name))

    assert discovered == BRANCH_OWNED_BUILDERS | REVIEWED_GLOBAL_BUILDERS
    for relative_path, _function_name in BRANCH_OWNED_BUILDERS:
        source = (REPO_ROOT / relative_path).read_text()
        assert "branch_mutable_key" in source or "current_project_branch_namespace" in source, (
            f"{relative_path} owns mutable inherited-asset Redis keys without "
            "the central branch namespace"
        )

    # The one reviewed-global builder that names a project: a basemap slot is
    # exempt from the BRANCH boundary, never from the tenant one. Two tenants
    # sharing a slot would serve one tenant's imagery bill and cache to the
    # other, so the tenant token and the project id stay in the key.
    from backend.api.network.basemap import _tile_cache_key

    tile_key = _tile_cache_key(
        tenant_token=str(uuid.uuid4()),
        project_id=uuid.uuid4(),
        identity="osm|3|4|5",
    )
    other_tenant_key = _tile_cache_key(
        tenant_token=str(uuid.uuid4()),
        project_id=uuid.uuid4(),
        identity="osm|3|4|5",
    )
    assert tile_key != other_tenant_key


def test_child_table_writes_cannot_mutate_an_inherited_parent() -> None:
    branch_id = uuid.uuid4()
    main_table = SimpleNamespace(project_branch_id=None)
    branch_table = SimpleNamespace(project_branch_id=branch_id)

    _assert_datatable_write_scope(main_table)
    with selected_branch_scope(branch_id):
        _assert_datatable_write_scope(branch_table)
        with pytest.raises(BranchScopeViolation, match="Main DataTable"):
            _assert_datatable_write_scope(main_table)


def test_irreversible_main_storage_mutation_fails_before_side_effects() -> None:
    assert_main_branch_external_mutation("project cleanup")
    with selected_branch_scope(uuid.uuid4()):
        with pytest.raises(BranchScopeViolation, match="Main-only external mutation"):
            assert_main_branch_external_mutation("project cleanup")


def test_every_datatable_transaction_constructor_checks_parent_scope_first() -> None:
    constructor_files = {
        str(path.relative_to(REPO_ROOT))
        for path in (REPO_ROOT / "backend").rglob("*.py")
        if "backend/tests/" not in str(path)
        and "backend/models/" not in str(path)
        and "DataTableTransaction(" in path.read_text()
    }
    assert constructor_files == {
        "backend/core/ops/project_artifact_recovery.py",
        "backend/core/ops/project_artifact_recovery_native.py",
        "backend/core/tables/transactions/commits.py",
        "backend/core/tables/transactions/copy_publication.py",
        "backend/core/tables/transactions/compaction_groups.py",
        "backend/core/tables/transactions/iceberg_commits.py",
        "backend/core/tables/transactions/row_rewrite.py",
        "backend/core/tables/transactions/row_rewrite_iceberg.py",
        "backend/core/tables/transactions/upserts.py",
    }
    for relative_path in constructor_files:
        assert "_assert_datatable_write_scope" in (REPO_ROOT / relative_path).read_text(), (
            f"{relative_path} writes child storage without checking its parent branch"
        )


def test_opensearch_queries_cannot_omit_the_selected_branch() -> None:
    branch_id = uuid.uuid4()
    main_body = build_query_body(
        q="",
        filters=SearchFilters(),
        is_admin=True,
        accessible_ids=set(),
        size=10,
        from_=0,
    )
    with selected_branch_scope(branch_id):
        branch_body = build_query_body(
            q="",
            filters=SearchFilters(),
            is_admin=True,
            accessible_ids=set(),
            size=10,
            from_=0,
        )

    def namespaces(body: dict) -> list[str]:
        clauses = body["query"]["bool"]["filter"]
        matches = [
            clause["terms"][BRANCH_NAMESPACE_FIELD]
            for clause in clauses
            if BRANCH_NAMESPACE_FIELD in clause.get("terms", {})
        ]
        assert len(matches) == 1
        return matches[0]

    assert namespaces(main_body) == [MAIN_BRANCH_NAMESPACE]
    assert namespaces(branch_body) == [MAIN_BRANCH_NAMESPACE, str(branch_id)]


def test_all_opensearch_physical_access_uses_reviewed_branch_boundaries() -> None:
    """New OpenSearch call sites require an explicit isolation decision."""

    search_root = REPO_ROOT / "backend" / "modules"
    accessors: set[str] = set()
    # These exact calls use redis.Redis, not OpenSearch. Keep the expressions
    # pinned so a new client call in either module is still reviewed.
    redis_deletes = {
        ("backend/modules/ontology/timeseries/summary_page_cache.py", "client.delete(*keys)"),
        (
            "backend/modules/ontology/timeseries/summary_subset_proof.py",
            "client.delete(_key(context, 'requested'))",
        ),
    }
    seen_redis_deletes = set()
    for path in search_root.rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        relative_path = str(path.relative_to(REPO_ROOT))
        if relative_path == "backend/modules/ontology/timeseries/summary_page_cache.py":
            helper = next(
                n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_client"
            )
            assert ast.unparse(helper.returns) == "redis.Redis"
            assert ast.unparse(helper.body[0]) == "return cache_client()"
        if relative_path == "backend/modules/ontology/timeseries/summary_subset_proof.py":
            function = next(
                n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "request_proof"
            )
            assert ast.unparse(function.args.args[0].annotation) == "redis.Redis"
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr not in {"index", "delete", "search"}:
                continue
            source = ast.get_source_segment(path.read_text(), node.func.value) or ""
            if source == "client":
                call = (relative_path, ast.unparse(node))
                if call in redis_deletes:
                    seen_redis_deletes.add(call)
                else:
                    accessors.add(relative_path)

    assert seen_redis_deletes == redis_deletes
    assert accessors == {
        "backend/modules/assets/workspace_search.py",
        "backend/modules/search/indexer.py",
    }
    for relative_path in accessors:
        source = (REPO_ROOT / relative_path).read_text()
        assert "build_query_body" in source or "branch_owned_physical_id" in source, (
            f"{relative_path} reaches OpenSearch without the branch boundary"
        )


def test_pgvector_is_the_only_physical_vector_store() -> None:
    """A new backend cannot silently bypass the central namespace guard."""

    implementations = set()
    for path in (REPO_ROOT / "backend").rglob("*.py"):
        if "backend/tests/" in str(path):
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            base_names = {base.id for base in node.bases if isinstance(base, ast.Name)}
            if "VectorStore" in base_names:
                implementations.add((str(path.relative_to(REPO_ROOT)), node.name))

    assert implementations == {
        ("backend/core/vectors/collection_vector_store.py", "CollectionVectorStore"),
        ("backend/core/vectors/pgvector.py", "PgVectorStore"),
    }
    pgvector_source = (REPO_ROOT / "backend/core/vectors/pgvector.py").read_text()
    for required in (
        "branch_owned_physical_id",
        "visible_project_branch_namespaces",
        "exact_branch_filter",
    ):
        assert required in pgvector_source
