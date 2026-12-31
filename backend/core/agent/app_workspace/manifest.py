"""The paginated source manifest both app workspace tools report."""

from __future__ import annotations

from typing import Any

from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.run_path import app_run_path


def workspace_manifest(
    workspace: AppWorkspace, tool_input: dict[str, Any] | None = None
) -> dict[str, Any]:
    params = tool_input or {}
    offset = int(params.get("offset") or 0)
    limit = int(params.get("limit") or 100)
    if offset < 0 or limit < 1 or limit > 100:
        raise ValueError("offset must be non-negative and limit must be 1-100")
    directories = sorted(workspace.source_directories)
    files = [
        {"path": path, "chars": len(content), "bytes": len(content.encode("utf-8"))}
        for path, content in sorted(workspace.source_files.items())
    ]
    next_offset = offset + limit
    return {
        "id": str(workspace.id),
        "project_id": str(workspace.project_id),
        "name": workspace.name,
        "run_path": app_run_path(workspace.project_id, workspace.id),
        "description": workspace.description,
        "revision": workspace.revision,
        "dependencies": dict(workspace.dependencies),
        "directories": directories[offset:next_offset],
        "files": files[offset:next_offset],
        "total_directories": len(directories),
        "total_files": len(files),
        "offset": offset,
        "has_more": next_offset < max(len(directories), len(files)),
        "next_offset": (next_offset if next_offset < max(len(directories), len(files)) else None),
    }


__all__ = ["workspace_manifest"]
