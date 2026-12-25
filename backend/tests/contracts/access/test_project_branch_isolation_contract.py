"""Sacred boundaries for project-branch read isolation.

A project branch is a copy-on-write overlay. Main records may be inherited,
but branch-owned assets and workspaces must never appear in Main or a sibling
branch, whether reached through a gallery query or a direct API lookup.
"""

from __future__ import annotations

import ast
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.ontology.branch_scope import (
    project_branch_scope as branch_scope,
)
from backend.core.ontology.branch_scope import (
    scoped_row_visible,
)
from backend.core.project_branches.contract import (
    ASYNC_ACTOR_BRANCH_POLICIES,
    CROSS_BRANCH_LOOKUP_MODULES,
)
from backend.modules.assets.registry import all_kinds, gallery_visible_kinds
from backend.modules.assets.workspace_query import _kind_select_all, _kind_selects
from backend.modules.ontology.operations.run_queries import _operator_queue_scope_clause
from backend.tests.contracts.access.project_branch_actor_assertions import (
    actor_uses_discovered_branch_scope,
    assert_viewer_bound_actor,
)

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
API_ROOT = REPO_ROOT / "backend" / "api"
BRANCH_PROVIDER = (
    REPO_ROOT / "frontend" / "src" / "modules" / "branches" / "ProjectBranchProvider.tsx"
)
ACTIVE_AGENT_RUN_REGISTRY = (
    REPO_ROOT / "frontend" / "src" / "modules" / "branches" / "activeProjectAgentRun.ts"
)
EXTRACTION_RUNNER_DB = (
    REPO_ROOT / "backend" / "modules" / "ontology" / "extraction_batch" / "runner_db.py"
)
RESOLUTION_SQL_WRITES = {
    "backend/modules/ontology/identity_resolution/decisions/decisions_sql.py": (
        "project_branch_id",
        ":project_branch_id",
        "ON CONFLICT (",
    ),
    "backend/modules/ontology/identity_resolution/revisions/revision_fast_pairs_sql.py": (
        "project_branch_id",
        ":project_branch_id",
    ),
    "backend/modules/ontology/identity_resolution/revisions/revision_membership_writes.py": (
        "project_branch_id",
        "current_project_branch_id()",
    ),
}
BRANCH_SCOPED_API_MODELS = {
    "DataTable",
    "FileAsset",
    "ManagedPipelineDefinition",
    "ModelAsset",
    "ModelDeployment",
    "ModelRun",
    "ModelVersion",
    "TabularOntologyMapping",
}
MAIN_ONLY_SCHEDULERS = {
    "backend/core/transforms/scheduler.py": (
        "main_owned_clause(Transform)",
        1,
    ),
    "backend/modules/managed_pipelines/dispatch/triggers.py": (
        "main_owned_clause(ManagedPipelineDefinition)",
        2,
    ),
    "backend/modules/managed_pipelines/connector_pipelines/dispatch.py": (
        "not is_main_owned(connector)",
        1,
    ),
}


def test_main_and_sibling_branches_never_see_branch_owned_records() -> None:
    """Main is inherited; each branch overlay is private to its owning branch."""

    branch_a = uuid.uuid4()
    branch_b = uuid.uuid4()
    main = SimpleNamespace(project_branch_id=None)
    owned_by_a = SimpleNamespace(project_branch_id=branch_a)
    owned_by_b = SimpleNamespace(project_branch_id=branch_b)

    assert scoped_row_visible(main)
    assert not scoped_row_visible(owned_by_a)
    assert not scoped_row_visible(owned_by_b)
    with branch_scope(branch_a):
        assert scoped_row_visible(main)
        assert scoped_row_visible(owned_by_a)
        assert not scoped_row_visible(owned_by_b)
    with branch_scope(branch_b):
        assert scoped_row_visible(main)
        assert not scoped_row_visible(owned_by_a)
        assert scoped_row_visible(owned_by_b)


def _direct_scoped_model_gets(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(), filename=str(path))
    violations: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "get" or not node.args:
            continue
        model = node.args[0]
        if isinstance(model, ast.Name) and model.id in BRANCH_SCOPED_API_MODELS:
            violations.append((node.lineno, model.id))
    return violations


def test_project_asset_queries_scope_every_registered_branch_model() -> None:
    """Registry additions cannot silently bypass workspace branch filtering."""

    scoped_kinds = []
    for info in gallery_visible_kinds():
        model = info.model_loader()
        scope_columns = {
            column
            for column in ("project_branch_id", "project_branch_id")
            if hasattr(model, column)
        }
        if not scope_columns:
            continue
        scoped_kinds.append(info.kind.value)
        for statement in (
            *_kind_selects(info, uuid.uuid4()),
            _kind_select_all(info),
        ):
            sql = str(statement)
            for column in scope_columns:
                assert column in sql, (
                    f"{info.kind.value} carries {column} but its project asset "
                    "query does not enforce that branch boundary"
                )

    assert {"datatable", "file", "workflow_automation"} <= set(scoped_kinds)


def test_branch_scoped_models_use_governed_direct_lookup_boundary() -> None:
    """Direct API reads may not bypass branch-aware lookup helpers."""

    failures: list[str] = []
    for path in sorted(API_ROOT.rglob("*.py")):
        for line, model in _direct_scoped_model_gets(path):
            failures.append(
                f"{path.relative_to(REPO_ROOT)}:{line} loads {model} with "
                "session.get instead of visible_scoped_row_or_none"
            )
    assert not failures, "Branch-owned records would leak through direct API reads:\n" + "\n".join(
        failures
    )


def test_all_registered_scoped_models_use_a_supported_scope_column() -> None:
    """Keep the branch model surface explicit and mechanically discoverable."""

    for info in all_kinds():
        model = info.model_loader()
        scoped = hasattr(model, "project_branch_id") or hasattr(model, "project_branch_id")
        assert not info.is_project_scoped or scoped, (
            f"{info.kind.value} is project-scoped but has no project-branch namespace"
        )
        if scoped:
            assert info.is_project_scoped


def test_cross_branch_lookup_escape_hatch_has_an_exact_reviewed_inventory() -> None:
    """New scope bypasses require an explicit architecture-contract decision."""

    actual = {
        str(path.relative_to(REPO_ROOT))
        for path in (REPO_ROOT / "backend").rglob("*.py")
        if "include_all_project_branches=True" in path.read_text()
        and "backend/tests/" not in str(path)
    }
    assert actual == set(CROSS_BRANCH_LOOKUP_MODULES), (
        "Cross-branch reads must bind explicit authorized owners "
        "or bounded lifecycle/worker recovery. "
        f"Unreviewed: {sorted(actual - set(CROSS_BRANCH_LOOKUP_MODULES))}; "
        f"stale policy: {sorted(set(CROSS_BRANCH_LOOKUP_MODULES) - actual)}"
    )
    assert all(reason.strip() for reason in CROSS_BRANCH_LOOKUP_MODULES.values())


@pytest.mark.parametrize(
    "module,count",
    [
        ("backend/core/ontology/branch_asset_reads.py", 2),
        ("backend/modules/project_branches/type_content_integrity.py", 1),
        ("backend/core/ontology/provenance/document_citations.py", 1),
        ("backend/core/ontology/provenance/property_sources.py", 1),
        ("backend/core/ontology/provenance/read.py", 4),
        ("backend/modules/project_branches/merge_leftover_types.py", 1),
        ("backend/modules/modeling/runner_inference.py", 2),
        ("backend/modules/modeling/serving_cost.py", 2),
    ],
)
def test_explicit_owner_and_runner_discovery_queries_keep_their_reviewed_count(module, count):
    keywords = [
        keyword
        for node in ast.walk(ast.parse((REPO_ROOT / module).read_text()))
        if isinstance(node, ast.Call)
        for keyword in node.keywords
        if keyword.arg == "include_all_project_branches"
    ]
    assert len(keywords) == count
    assert all(
        isinstance(keyword.value, ast.Constant) and keyword.value.value is True
        for keyword in keywords
    )


def _dramatiq_actors(path: Path) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    tree = ast.parse(path.read_text(), filename=str(path))
    actors: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            expression = decorator.func if isinstance(decorator, ast.Call) else decorator
            if (
                isinstance(expression, ast.Attribute)
                and isinstance(expression.value, ast.Name)
                and expression.value.id == "dramatiq"
                and expression.attr == "actor"
            ):
                actors.append(node)
                break
    return actors


def test_every_async_actor_has_an_enforced_project_branch_policy() -> None:
    """A new queue consumer cannot silently omit branch routing."""

    actual: dict[str, tuple[Path, ast.FunctionDef | ast.AsyncFunctionDef]] = {}
    for path in sorted((REPO_ROOT / "backend" / "workers").rglob("*.py")):
        for actor in _dramatiq_actors(path):
            key = f"{path.relative_to(REPO_ROOT)}:{actor.name}"
            actual[key] = (path, actor)

    assert set(actual) == set(ASYNC_ACTOR_BRANCH_POLICIES), (
        "Every Dramatiq actor requires a reviewed branch runtime policy. "
        f"Unreviewed: {sorted(set(actual) - set(ASYNC_ACTOR_BRANCH_POLICIES))}; "
        f"stale policy: {sorted(set(ASYNC_ACTOR_BRANCH_POLICIES) - set(actual))}"
    )

    for key, (path, actor) in actual.items():
        policy, reason = ASYNC_ACTOR_BRANCH_POLICIES[key]
        assert reason.strip(), f"{key} has no branch-policy rationale"
        source = ast.get_source_segment(path.read_text(), actor) or ""
        if policy == "routed":
            argument_names = {
                argument.arg
                for argument in (*actor.args.posonlyargs, *actor.args.args, *actor.args.kwonlyargs)
            }
            assert "project_branch_id" in argument_names, (
                f"{key} must carry project_branch_id in its durable queue message"
            )
            assert "selected_branch_scope" in source, (
                f"{key} must enter the routed branch before project work"
            )
            assert "resolve_project_branch_argument" in source, (
                f"{key} must retain broker middleware scope when no explicit route is passed"
            )
        elif policy == "discovered":
            assert actor_uses_discovered_branch_scope(path, actor, REPO_ROOT), (
                f"{key} must discover its persisted branch and enter that scope before project work"
            )
        elif policy == "viewer_bound":
            assert_viewer_bound_actor(key, source, REPO_ROOT)
        elif policy == "branch_control":
            assert "selected_branch_scope" in source or actor.name == "run_project_branch_actor"
        else:
            assert policy == "main_only", f"{key} has unknown branch policy {policy!r}"
            if key == "backend/workers/app_build.py:build_public_app":
                assert "selected_branch_scope(None)" in source


def test_worker_broker_carries_branch_scope_across_every_queue_boundary() -> None:
    """Actor dispatch cannot bypass branch routing by omitting a custom arg."""

    from dramatiq.middleware import Retries

    from backend.workers import ProjectBranchContextMiddleware, broker

    assert any(
        isinstance(middleware, ProjectBranchContextMiddleware) for middleware in broker.middleware
    ), "the worker broker must stamp and restore branch context for every actor message"
    branch_index = next(
        index
        for index, middleware in enumerate(broker.middleware)
        if isinstance(middleware, ProjectBranchContextMiddleware)
    )
    retry_index = next(
        index
        for index, middleware in enumerate(broker.middleware)
        if isinstance(middleware, Retries)
    )
    assert branch_index < retry_index, "retry middleware must preserve the original branch context"


def test_only_governed_merge_can_enable_branch_promotion() -> None:
    actual = {
        str(path.relative_to(REPO_ROOT))
        for path in (REPO_ROOT / "backend").rglob("*.py")
        if 'session.info["allow_project_branch_promotion"]' in path.read_text()
        and "backend/tests/" not in str(path)
    }
    assert actual == {
        "backend/modules/project_branches/merge.py",
        "backend/scripts/repairs/repair_hidden_branch_rows.py",
    }


def test_unattended_schedulers_select_main_definitions_only() -> None:
    """Branches retain schedules as data but never enter unattended dispatch."""

    for relative_path, (required_fragment, expected_count) in MAIN_ONLY_SCHEDULERS.items():
        source = (REPO_ROOT / relative_path).read_text()
        assert source.count(required_fragment) == expected_count, (
            f"{relative_path} must explicitly constrain every unattended scheduler query to Main"
        )


def test_frontend_branch_switch_is_atomic_and_remounts_project_state() -> None:
    """A switch installs API scope before replacing every project view."""

    source = BRANCH_PROVIDER.read_text()
    selection = source.split("const selectEnvironment", 1)[1].split(
        "const createBranch",
        1,
    )[0]
    assert selection.index("applyScope(environment)") < selection.index(
        "setActiveId(environment.id)"
    )
    assert (
        'const scopeKey = `${projectId ?? "global"}:${project?.tenant_id ?? ""}:'
        '${activeEnvironment?.id ?? "main"}`;'
    ) in source
    assert "branchSelectionReady && appliedScopeKey === scopeKey" in source
    assert '<Fragment key={`${projectId ?? "global"}:${scopeKey}`}>' in source


def test_branch_scope_transition_has_reviewed_interactive_paths() -> None:
    """Only direct or shell-relayed checkout may move an agent."""

    production_python = (
        path for path in (REPO_ROOT / "backend").rglob("*.py") if "backend/tests/" not in str(path)
    )
    pin_callers = {
        str(path.relative_to(REPO_ROOT))
        for path in production_python
        if "pin_project_branch(" in path.read_text()
    }
    assert pin_callers == {
        "backend/core/agent/project_branch_tool.py",
        "backend/core/agent/shell_runtime/tool.py",
        "backend/core/ontology/branch_scope.py",
        "backend/workers/__init__.py",
    }
    rebind_users = {
        str(path.relative_to(REPO_ROOT))
        for path in (REPO_ROOT / "backend").rglob("*.py")
        if "agent_checkout_rebind_target" in path.read_text() and "backend/tests/" not in str(path)
    }
    assert rebind_users == {
        "backend/core/agent/project_branch_tool.py",
        "backend/core/ontology/branch_scope.py",
    }


def test_frontend_blocks_branch_switch_while_an_agent_run_is_active() -> None:
    provider = BRANCH_PROVIDER.read_text()
    registry = ACTIVE_AGENT_RUN_REGISTRY.read_text()
    assert "stopCurrentBranchAgents(environment.id)" in provider
    assert "stopCurrentBranchAgents(null)" in provider
    assert "branchApi.stopAgents(projectId, activeId)" in provider
    assert provider.index("stopProjectAgentRunsBeforeSwitch") < provider.index(
        "applyScope(environment)"
    )
    assert "await Promise.all(initial.map((run) => run.requestStop?.()))" in registry
    assert "while (conflicting().length" in registry
    assert "Stop the running agent and wait for it to finish" in registry


def test_agent_checkout_moves_the_visible_run_with_the_branch() -> None:
    provider = BRANCH_PROVIDER.read_text()
    registry = ACTIVE_AGENT_RUN_REGISTRY.read_text()
    pump = (REPO_ROOT / "frontend" / "src" / "hooks" / "researchStreamPump.ts").read_text()
    tool = (REPO_ROOT / "backend" / "core" / "agent" / "project_branch_tool.py").read_text()
    assert "rebindProjectAgentRunToBranch(projectId, conversationId, target.id)" in provider
    assert "export function rebindProjectAgentRunToBranch" in registry
    assert "conversationId: result.conversation_id" in pump
    assert '"conversation_id": str(context.conversation_id)' in tool


def test_approval_queue_is_exactly_scoped_to_the_selected_branch() -> None:
    main_clause = str(_operator_queue_scope_clause())
    assert "project_branch_id IS NULL" in main_clause
    assert "pending_approval" not in main_clause
    branch_id = uuid.uuid4()
    with branch_scope(branch_id):
        branch_clause = _operator_queue_scope_clause()
        compiled = branch_clause.compile()
        assert "project_branch_id =" in str(compiled)
        assert branch_id in compiled.params.values()


def test_extraction_runner_raw_sql_uses_exact_branch_predicates() -> None:
    """Extraction claims, progress, and ledgers may not cross branches."""

    source = EXTRACTION_RUNNER_DB.read_text()
    tree = ast.parse(source, filename=str(EXTRACTION_RUNNER_DB))
    raw_sql_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "text"
    ]
    assert raw_sql_calls
    for call in raw_sql_calls:
        sql = ast.get_source_segment(source, call) or ""
        if "ontology_extraction_batch" not in sql:
            continue
        assert (
            "_in_scope_sql(" in sql or "INSERT INTO ontology_extraction_batch_documents" in sql
        ), f"raw extraction SQL at line {call.lineno} lacks an exact branch predicate"
    # The scope predicate is the exact label comparison, not Main-or-branch visibility.
    assert 'same_scope_sql("project_branch_id", ":project_branch_id", left_table=table)' in source


def test_raw_resolution_writes_carry_the_branch_namespace() -> None:
    """Bulk SQL must not bypass the ORM branch-write guard."""

    for relative_path, required_fragments in RESOLUTION_SQL_WRITES.items():
        source = (REPO_ROOT / relative_path).read_text()
        for fragment in required_fragments:
            assert fragment in source, (
                f"{relative_path} omits required branch SQL fragment {fragment!r}"
            )


def test_extraction_raw_sql_uses_branch_predicates_and_parameters() -> None:
    for relative_path in (
        "backend/modules/ontology/extraction_batch/scope.py",
        "backend/modules/ontology/extraction_batch/runner_worker.py",
    ):
        source = (REPO_ROOT / relative_path).read_text()
        assert "branch_scope_sql_params" in source
        assert "branch" in source
    scope_source = (REPO_ROOT / "backend/modules/ontology/extraction_batch/scope.py").read_text()
    assert "branch_resource_overlay_predicate_sql" in scope_source
    worker_source = (
        REPO_ROOT / "backend/modules/ontology/extraction_batch/runner_worker.py"
    ).read_text()
    assert "exact_branch_predicate_sql" in worker_source
