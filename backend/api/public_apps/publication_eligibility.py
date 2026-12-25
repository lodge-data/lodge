"""Refuse public links whose source app is unavailable to anonymous visitors."""

from fastapi import HTTPException

from backend.api.deps import get_session
from backend.api.public_apps.scope import PublicAppRequest
from backend.models.workspaces.app import AppWorkspace
from backend.modules.public_apps import PublicAppScope
from backend.modules.public_apps.access import ACCESS_LINK
from backend.modules.public_apps.availability import workspace_is_visible


def require_anonymous_source(workspace: AppWorkspace) -> None:
    # Before the first publication exists, its app ID names the prospective
    # anonymous reader. This principal has no grants, just like a live visitor.
    scope = PublicAppScope(
        publication_id=workspace.id,
        app_workspace_id=workspace.id,
        project_id=workspace.project_id,
        tenant_id=workspace.tenant_id,
        display_name=workspace.name,
        mode=ACCESS_LINK,
    )
    app = PublicAppRequest(scope=scope, token="")
    with app.read_scope(), get_session() as visibility:
        visible = workspace_is_visible(visibility, scope)
    if not visible:
        raise HTTPException(
            status_code=409,
            detail=(
                "This app is private or restricted. In Library, review its sharing or move it "
                "from My files to a shared folder before publishing a link for anyone."
            ),
        )
