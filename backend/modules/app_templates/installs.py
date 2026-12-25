"""The template installs of a project, each with whether its template has an update.

An install has an update when its template is still published, visible to the
project, and has a later version than the one the install is on. Installs
whose app the caller cannot see, or whose app was deleted, are left out: the
governed session reads apps, so row security hides another person's private
apps.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, NamedTuple

from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.app_templates import AppTemplate, AppTemplateInstall, AppTemplateVersion
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_templates.catalog import visible_to


class _InstallRow(NamedTuple):
    id: uuid.UUID
    app_workspace_id: uuid.UUID | None
    template_id: uuid.UUID | None
    version_id: uuid.UUID | None
    installed_at: datetime
    #: The last update's time, as the update report records it.
    last_updated_at: str | None


def list_installs(
    session: Session, project: Project, *, app_workspace_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    """The project's installs, or only the one of ``app_workspace_id``.

    Reads only the columns the listing shows: never an install's stored base app
    or an app's source.
    """
    query = sa_select(
        col(AppTemplateInstall.id),
        col(AppTemplateInstall.app_workspace_id),
        col(AppTemplateInstall.template_id),
        col(AppTemplateInstall.version_id),
        col(AppTemplateInstall.installed_at),
        col(AppTemplateInstall.updates)[-1]["updated_at"].astext,
    ).where(col(AppTemplateInstall.project_id) == project.id)
    if app_workspace_id is not None:
        query = query.where(col(AppTemplateInstall.app_workspace_id) == app_workspace_id)
    installs = [
        _InstallRow(*row)
        for row in session.execute(
            query.order_by(col(AppTemplateInstall.installed_at), col(AppTemplateInstall.id))
        ).all()
    ]
    app_ids = [install.app_workspace_id for install in installs if install.app_workspace_id]
    apps: dict[uuid.UUID, str] = {
        app_id: name
        for app_id, name in session.exec(
            select(col(AppWorkspace.id), col(AppWorkspace.name))
            .where(col(AppWorkspace.id).in_(app_ids))
            .where(col(AppWorkspace.archived_at).is_(None))
        ).all()
    }
    template_ids = {install.template_id for install in installs if install.template_id}
    version_ids = {install.version_id for install in installs if install.version_id}
    with tenant_scope(None):
        templates = {
            row.id: row
            for row in session.exec(
                select(AppTemplate).where(col(AppTemplate.id).in_(template_ids))
            ).all()
        }
        versions: dict[uuid.UUID, int] = {
            version_id: number
            for version_id, number in session.exec(
                select(AppTemplateVersion.id, AppTemplateVersion.version).where(
                    col(AppTemplateVersion.id).in_(version_ids)
                )
            ).all()
        }
    listing = []
    for install in installs:
        app_name = apps.get(install.app_workspace_id) if install.app_workspace_id else None
        if app_name is None:
            continue
        template = templates.get(install.template_id) if install.template_id else None
        available = (
            template is not None and template.archived_at is None and visible_to(template, project)
        )
        current = versions.get(install.version_id) if install.version_id else None
        latest = template.version if available and template is not None else None
        listing.append(
            {
                "id": str(install.id),
                "app_workspace_id": str(install.app_workspace_id),
                "app_name": app_name,
                "template_id": str(template.id) if template is not None else None,
                "template_name": template.name if template is not None else None,
                "template_status": (
                    "deleted" if template is None else "available" if available else "unpublished"
                ),
                "version": current,
                "latest_version": latest,
                "update_available": (
                    current is not None and latest is not None and latest > current
                ),
                "installed_at": install.installed_at.isoformat(),
                "last_updated_at": install.last_updated_at,
            }
        )
    return listing
