"""What a publisher is told about an app before and after it is published."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.app_workspaces.embedded_data_guard import (
    embedded_data_findings,
    embedded_data_notice,
)
from backend.modules.public_apps.access import ACCESS_LINK, AccessOwner, access_policy
from backend.modules.public_apps.read_types import unlimited_warning
from backend.modules.public_apps.service import publication_read_limit
from backend.modules.public_apps.tiles import InvalidTileManifest


def publish_warnings(
    session: Session, workspace: AppWorkspace, publication: PublicAppPublication | None
) -> list[str]:
    """Hardcoded data in the app's source, and an open link that gives out every record."""

    notice = embedded_data_notice(embedded_data_findings(workspace.source_files))
    warnings = [] if notice is None else [notice]
    access = access_policy(
        session,
        AccessOwner(
            tenant_id=workspace.tenant_id,
            project_id=workspace.project_id,
            app_workspace_id=workspace.id,
        ),
    )
    if access is not None and access.mode == ACCESS_LINK:
        try:
            unlimited = unlimited_warning(publication_read_limit(session, publication, workspace))
        except InvalidTileManifest as exc:
            unlimited = str(exc)
        if unlimited is not None:
            warnings.append(unlimited)
    return warnings


__all__ = ["publish_warnings"]
