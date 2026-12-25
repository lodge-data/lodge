"""Changed-files-only edits of an app's source tree.

One implementation shared by the agent tool (``control_app_workspace``
``apply_patch`` / ``update_files``) and ``PATCH /api/app-workspaces/{id}``, so a
patch produces the same bytes whichever door it comes through.

Order within one call: ``delete_paths``, then ``files_upsert`` and
``directories_upsert``, then ``patch`` against the tree those produced. The
result is a complete tree for ``update_app_workspace``; nothing is written here,
so a bad patch leaves the workspace untouched. Every refusal from either door
ends with ``SOURCE_EDIT_HINT`` (the accepted patch formats and "never resend
unchanged files"), attached in one place, so the caller corrects the request
instead of resending the whole app.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from backend.models.workspaces.app import AppWorkspace, AppWorkspaceUpdate
from backend.models.workspaces.app_contracts import (
    SOURCE_EDIT_HINT,
    validate_source_files,
    validate_source_path,
)
from backend.modules.app_workspaces.ide_filesystem import (
    canonical_package_json,
    dependencies_from_package_json,
)
from backend.modules.app_workspaces.source_patch import apply_source_patch


@dataclass(frozen=True)
class PlannedSource:
    source_files: dict[str, str]
    source_directories: list[str]
    dependencies: dict[str, str]


def plan_source_changes(
    workspace: AppWorkspace,
    *,
    patch: Any = None,
    files_upsert: Any = None,
    directories_upsert: Any = None,
    delete_paths: Any = None,
) -> PlannedSource:
    with _actionable_refusals():
        return _plan(workspace, patch, files_upsert, directories_upsert, delete_paths)


def _plan(
    workspace: AppWorkspace,
    patch: Any,
    files_upsert: Any,
    directories_upsert: Any,
    delete_paths: Any,
) -> PlannedSource:
    if patch is not None and (not isinstance(patch, str) or not patch):
        raise ValueError("patch must be a non-empty string")
    files_upsert = {} if files_upsert is None else files_upsert
    directories_upsert = [] if directories_upsert is None else directories_upsert
    delete_paths = [] if delete_paths is None else delete_paths
    if not isinstance(files_upsert, dict):
        raise ValueError("files_upsert must be an object")
    if not isinstance(directories_upsert, list):
        raise ValueError("directories_upsert must be an array")
    if not isinstance(delete_paths, list):
        raise ValueError("delete_paths must be an array")
    if patch is None and not files_upsert and not directories_upsert and not delete_paths:
        raise ValueError("requires files_upsert, directories_upsert, delete_paths, and/or patch")

    files = dict(workspace.source_files)
    files.setdefault("package.json", canonical_package_json(None, dict(workspace.dependencies)))
    directories = list(workspace.source_directories)
    targets = [validate_source_path(path) for path in delete_paths]
    overlap = sorted(set(targets) & set(files_upsert))
    if overlap:
        raise ValueError(f"paths cannot be both upserted and deleted: {overlap}")
    for target in targets:
        files, directories = _without(files, directories, target)
    files.update(files_upsert)
    directories = sorted(
        {*directories, *(validate_source_path(path) for path in directories_upsert)}
    )
    if patch is not None:
        files = apply_source_patch(files, patch).files
    dependencies = dependencies_from_package_json(files)
    return PlannedSource(files, directories, dependencies)


def resolve_update_sources(
    workspace: AppWorkspace, body: AppWorkspaceUpdate
) -> tuple[dict[str, str] | None, list[str] | None, dict[str, str] | None]:
    """The (source_files, source_directories, dependencies) a PATCH body asks for.

    ``source_files`` without ``replace_source_files`` is an upsert of exactly
    those files, the same as ``files_upsert``. Only ``replace_source_files:
    true`` makes it the whole tree, deleting every existing file it omits.
    """

    with _actionable_refusals():
        if body.replace_source_files:
            _check_replace_mode(body)
            return body.source_files, body.source_directories, body.dependencies
        if body.source_files is not None and body.files_upsert is not None:
            raise ValueError(
                "source_files and files_upsert are the same upsert; send the files in one of them"
            )
        files_upsert = body.source_files if body.source_files is not None else body.files_upsert
        changed_fields = any(
            value is not None
            for value in (body.patch, files_upsert, body.directories_upsert, body.delete_paths)
        )
        if not changed_fields:
            return None, body.source_directories, body.dependencies
        if body.source_directories is not None or body.dependencies is not None:
            raise ValueError(
                "dependencies and source_directories are derived from package.json and the "
                "changed-files fields; send package.json in the patch or files_upsert instead"
            )
        planned = _plan(
            workspace, body.patch, files_upsert, body.directories_upsert, body.delete_paths
        )
        return planned.source_files, planned.source_directories, planned.dependencies


@contextmanager
def _actionable_refusals() -> Iterator[None]:
    """The one place a refusal gains the accepted formats and the changed-files rule."""

    try:
        yield
    except ValueError as exc:
        raise type(exc)(f"{exc}\n\n{SOURCE_EDIT_HINT}") from exc


def _check_replace_mode(body: AppWorkspaceUpdate) -> None:
    if body.source_files is None:
        raise ValueError("replace_source_files requires source_files")
    validate_source_files(body.source_files)
    changed_fields = (body.patch, body.files_upsert, body.directories_upsert, body.delete_paths)
    if any(value is not None for value in changed_fields) or body.source_directories:
        raise ValueError(
            "replace_source_files (a whole-tree replacement) cannot be combined with patch, "
            "files_upsert, directories_upsert, delete_paths or source_directories"
        )


def _without(
    files: Mapping[str, str], directories: Sequence[str], target: str
) -> tuple[dict[str, str], list[str]]:
    prefix = f"{target}/"
    if (
        target not in files
        and target not in directories
        and not any(path.startswith(prefix) for path in files)
        and not any(d.startswith(prefix) for d in directories)
    ):
        raise ValueError(f"cannot delete {target!r}: no such file or directory")
    return (
        {
            path: text
            for path, text in files.items()
            if path != target and not path.startswith(prefix)
        },
        [d for d in directories if d != target and not d.startswith(prefix)],
    )


__all__ = ["PlannedSource", "plan_source_changes", "resolve_update_sources"]
