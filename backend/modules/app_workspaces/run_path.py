"""The frontend path that opens an app on its own: its run page.

One place for the route ``frontend/src/App.tsx`` serves at
``/projects/:projectId/apps/:workspaceId/run``. The Apps page links to it, the
MCP preview link points at it, and the screenshot service photographs it.
"""

from __future__ import annotations

import uuid


def app_run_path(project_id: uuid.UUID | str, workspace_id: uuid.UUID | str) -> str:
    """The run page of app ``workspace_id`` in ``project_id``."""

    return f"/projects/{project_id}/apps/{workspace_id}/run"


def app_view_as_path(project_id: uuid.UUID | str, workspace_id: uuid.UUID | str) -> str:
    """The page that opens app ``workspace_id`` as the person its ``as`` query names."""

    return f"/projects/{project_id}/apps/{workspace_id}/view-as"


__all__ = ["app_run_path", "app_view_as_path"]
