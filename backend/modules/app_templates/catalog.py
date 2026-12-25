"""The app template catalog: publish, unpublish and list installable templates.

Each source app has its own listing. Each publish whose definitions differ from
the latest version appends a new immutable version; a publish that changes only
the card leaves the version as it is. Republishing restores an archived
listing. Installers read the latest version under the listing's visibility,
independently of their access to the source project.
"""

from __future__ import annotations

import uuid
from typing import Any, cast

from sqlalchemy import or_
from sqlalchemy.orm import QueryableAttribute
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.app_templates import (
    CATEGORIES,
    NAME_MAX_LENGTH,
    VISIBILITIES,
    VISIBILITY_EVERYONE,
    AppTemplate,
    AppTemplateVersion,
)
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.app_templates.content import (
    contents,
    read_installable,
    snapshot,
    snapshot_assets,
    template_problems,
)
from backend.modules.app_templates.errors import (
    AppTemplateError,
    AppTemplateForbidden,
    AppTemplateNotFound,
)
from backend.modules.app_templates.screenshots import screenshots_by_app
from backend.modules.app_templates.selection import select_app, snapshot_digest
from backend.modules.app_templates.sockets import (
    read_target_ontology,
    socket_listing,
    template_ontology,
)

#: A version's published snapshot, which the listing never loads whole.
_SNAPSHOT = cast("QueryableAttribute[Any]", AppTemplateVersion.definition)


def active_template(
    session: Session, project_id: uuid.UUID, app_id: uuid.UUID | None = None
) -> AppTemplate | None:
    """The project's published template row, if it is published."""
    with tenant_scope(None):
        query = (
            select(AppTemplate)
            .where(AppTemplate.project_id == project_id)
            .where(col(AppTemplate.archived_at).is_(None))
        )
        if app_id is not None:
            query = query.where(AppTemplate.source_app_id == app_id)
        rows = session.exec(query.limit(2)).all()
        if len(rows) > 1:
            raise AppTemplateError("Select an app to manage its listing.")
        return rows[0] if rows else None


def latest_version(session: Session, row: AppTemplate) -> AppTemplateVersion:
    """The version an install of ``row`` gets now."""
    return template_version(session, row, row.version)


def template_version(session: Session, row: AppTemplate, version: int) -> AppTemplateVersion:
    """Version ``version`` of the listing ``row``, or ``AppTemplateNotFound``."""
    with tenant_scope(None):
        found = session.exec(
            select(AppTemplateVersion)
            .where(AppTemplateVersion.template_id == row.id)
            .where(AppTemplateVersion.version == version)
        ).first()
    if found is None:
        raise AppTemplateNotFound(f"{row.name!r} has no version {version}.")
    return found


def publish_template(
    session: Session,
    *,
    project: Project,
    name: str,
    description: str | None,
    visibility: str,
    category: str | None,
    actor_id: uuid.UUID | None,
    actor_is_system_admin: bool,
    app_id: uuid.UUID | None = None,
    additional: list[uuid.UUID] | None = None,
    reviewed_snapshot: str | None = None,
) -> AppTemplate:
    """Publish ``project`` (or update its published card). Does not commit."""
    clean_name = name.strip()
    if not clean_name:
        raise AppTemplateError("A template needs a name.")
    if len(clean_name) > NAME_MAX_LENGTH:
        raise AppTemplateError(f"A template name is at most {NAME_MAX_LENGTH} characters.")
    if visibility not in VISIBILITIES:
        raise AppTemplateError(f"visibility must be one of {', '.join(VISIBILITIES)}.")
    if category is not None and category not in CATEGORIES:
        raise AppTemplateError(f"category must be one of {', '.join(CATEGORIES)}.")
    if visibility == VISIBILITY_EVERYONE and not actor_is_system_admin:
        raise AppTemplateForbidden(
            "Only a system administrator can publish a template for everyone."
        )
    session.exec(select(Project.id).where(Project.id == project.id).with_for_update()).one()
    template = read_installable(session, project, app_id)
    if app_id is not None:
        template = select_app(template, app_id, additional or []).template
        if reviewed_snapshot != snapshot_digest(template):
            raise AppTemplateError("The app or its dependencies changed. Review the package again.")
    problems = template_problems(session, template)
    if problems:
        raise AppTemplateError(
            "This project cannot be published as an app template: " + "; ".join(problems) + "."
        )
    with tenant_scope(None):
        row = session.exec(
            select(AppTemplate).where(
                AppTemplate.project_id == project.id,
                AppTemplate.source_app_id == template.apps[0].source_id,
            )
        ).first()
    if row is None:
        row = AppTemplate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_app_id=template.apps[0].source_id,
            name=clean_name,
            visibility=visibility,
            version=0,
        )
    definition = snapshot(template)
    if additional:
        definition["additional"] = [str(item) for item in additional]
    with tenant_scope(None):
        current = (
            session.exec(
                select(AppTemplateVersion.definition)
                .where(AppTemplateVersion.template_id == row.id)
                .where(AppTemplateVersion.version == row.version)
            ).first()
            if row.version
            else None
        )
    published_at = utcnow()
    if current != definition:
        row.version += 1
        session.add(row)
        session.flush()
        session.add(
            AppTemplateVersion(
                tenant_id=project.tenant_id,
                template_id=row.id,
                version=row.version,
                definition=definition,
                contents=contents(template),
                published_by=actor_id,
                published_at=published_at,
            )
        )
    row.name = clean_name
    row.description = (description or "").strip() or None
    row.visibility = visibility
    row.category = category
    row.published_by = actor_id
    row.published_at = published_at
    row.archived_at = None
    session.add(row)
    session.flush()
    return row


def unpublish_template(
    session: Session, project_id: uuid.UUID, app_id: uuid.UUID | None = None
) -> AppTemplate:
    """Archive the project's template row; earlier installs are untouched. Does not commit."""
    row = active_template(session, project_id, app_id)
    if row is None:
        raise AppTemplateNotFound("This project is not published as an app template.")
    row.archived_at = utcnow()
    session.add(row)
    session.flush()
    return row


def installable_template(session: Session, template_id: uuid.UUID, target: Project) -> AppTemplate:
    """The active template ``target`` may install, or ``AppTemplateNotFound``."""
    with tenant_scope(None):
        row = session.exec(select(AppTemplate).where(AppTemplate.id == template_id)).first()
    if row is None or row.archived_at is not None or not visible_to(row, target):
        raise AppTemplateNotFound("No app template with that id can be installed here.")
    return row


def visible_to(row: AppTemplate, target: Project) -> bool:
    if row.project_id == target.id:
        return False
    return row.visibility == VISIBILITY_EVERYONE or row.tenant_id == target.tenant_id


def list_installable(session: Session, target: Project) -> list[dict[str, Any]]:
    """Every active template ``target`` may install, as its store listing.

    Each carries its sockets with suggested bindings, the names of what else it
    installs, and its screenshots. Reads only the socket kinds of each latest
    version, never its whole definition.
    """
    with tenant_scope(None):
        results = session.exec(
            select(
                AppTemplate,
                _SNAPSHOT["entity_types"],
                _SNAPSHOT["relationship_types"],
                AppTemplateVersion.contents,
            )
            .join(
                AppTemplateVersion,
                (col(AppTemplateVersion.template_id) == col(AppTemplate.id))
                & (col(AppTemplateVersion.version) == col(AppTemplate.version)),
            )
            .where(col(AppTemplate.archived_at).is_(None))
            .where(AppTemplate.project_id != target.id)
            .where(
                or_(
                    col(AppTemplate.visibility) == VISIBILITY_EVERYONE,
                    col(AppTemplate.tenant_id).is_not_distinct_from(target.tenant_id),
                )
            )
            .order_by(col(AppTemplate.name), col(AppTemplate.id))
        ).all()
        tenant_ids = {row.tenant_id for row, *_ in results if row.tenant_id is not None}
        organizations = {
            tenant.id: tenant.name
            for tenant in session.exec(select(Tenant).where(col(Tenant.id).in_(tenant_ids))).all()
        }
    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        target_ontology = read_target_ontology(session, target.id)
    screenshots = screenshots_by_app(session, {row.source_app_id for row, *_ in results})
    listing = []
    for row, entity_types, relationship_types, listed_contents in results:
        sockets = socket_listing(
            template_ontology(snapshot_assets(entity_types), snapshot_assets(relationship_types)),
            target_ontology,
        )
        listing.append(
            {
                **template_card(row),
                "organization_name": organizations.get(row.tenant_id) if row.tenant_id else None,
                **sockets,
                "contents": listed_contents,
                "screenshots": screenshots.get(row.source_app_id, []),
            }
        )
    return listing


def template_card(row: AppTemplate) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "name": row.name,
        "description": row.description,
        "visibility": row.visibility,
        "category": row.category,
        "version": row.version,
        "published_at": row.published_at.isoformat(),
    }
