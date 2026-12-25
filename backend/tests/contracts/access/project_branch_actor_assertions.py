"""Reviewed branch restoration assertions for asynchronous actors."""

from __future__ import annotations

import ast
from pathlib import Path


def actor_uses_discovered_branch_scope(
    path: Path,
    actor: ast.FunctionDef | ast.AsyncFunctionDef,
    repo_root: Path,
) -> bool:
    """Accept inline discovery or a decorator whose imported module enforces it."""

    module_source = path.read_text()
    required = ("include_all_project_branches=True", "selected_branch_scope")
    if all(marker in module_source for marker in required):
        return True

    if actor.name == "certify_effective_memberships_actor":
        helper = repo_root / (
            "backend/modules/ontology/identity_resolution/revisions/revision_effective_certify.py"
        )
        certify = helper.read_text()
        return (
            "certify_active_revision(session, revision_id=parsed)" in ast.unparse(actor)
            and "FROM entity_graph_revisions WHERE id = :id" in certify
            and "with selected_branch_scope(owner.project_branch_id):" in certify
        )

    tree = ast.parse(module_source, filename=str(path))
    imported_decorators: dict[str, Path] = {}
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        module_path = repo_root / (node.module.replace(".", "/") + ".py")
        if not module_path.exists():
            continue
        for name in node.names:
            imported_decorators[name.asname or name.name] = module_path

    decorator_names = {
        decorator.id for decorator in actor.decorator_list if isinstance(decorator, ast.Name)
    }
    for decorator_name in decorator_names:
        helper_path = imported_decorators.get(decorator_name)
        if helper_path is None:
            continue
        helper_source = helper_path.read_text()
        if all(marker in helper_source for marker in required):
            return True
    return False


def assert_viewer_bound_actor(key: str, source: str, repo_root: Path) -> None:
    assert key == "backend/workers/library_transfers.py:run_library_transfer"
    assert 'viewer_binding_scope(request["binding"])' in source
    assert "from backend.modules.object_storage.read_bindings import viewer_binding_scope" in source
    for content_module in ("copy_run.py", "archive_run.py"):
        content = (repo_root / "backend/modules/library/transfers" / content_module).read_text()
        assert 'viewer_binding_scope(request["binding"])' in content
    binding = (repo_root / "backend/modules/object_storage/read_bindings.py").read_text()
    assert "selected_branch_scope(binding.branch)" in binding
