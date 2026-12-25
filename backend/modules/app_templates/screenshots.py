"""Screenshots on an app template's store listing.

A template project holds up to ``MAX_SCREENSHOTS`` images in listing order; the
first is the store card's cover. They belong to the project rather than to the
published row, so a publisher adds them before publishing, and the listing
shows a change as soon as it is made. People with ``project.settings.write`` on
the template project add, remove and reorder them.

An image is accepted only when it decodes as a JPEG, PNG or WebP of at most
``MAX_SCREENSHOT_PIXELS``. The stored content type comes from the decoded
format, never from the request, so a served image is always the type it claims.
The bytes are in object storage under the template project's storage scope.

Screenshots reach whoever the template is visible to, so while it is published
for everyone, only a system administrator adds or reorders them, the same rule
as publishing for everyone. Anyone who may change them may remove one.

Anyone the published template is visible to reads them through the template
(see ``template_screenshot``). That is the only cross-organization read, and it
is the same visibility rule the catalog applies.
"""

from __future__ import annotations

import io
import logging
import uuid
import warnings

from PIL import Image, UnidentifiedImageError
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.app_templates import VISIBILITY_EVERYONE, AppTemplate, AppTemplateScreenshot
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_templates.errors import (
    AppTemplateError,
    AppTemplateForbidden,
    AppTemplateNotFound,
)
from backend.modules.object_storage import project_storage_scope
from backend.modules.object_storage.factory import get_object_storage

logger = logging.getLogger(__name__)

MAX_SCREENSHOTS = 6
MAX_SCREENSHOT_BYTES = 4 * 1024 * 1024
#: A small file must not decode to a huge image.
MAX_SCREENSHOT_PIXELS = 8192 * 8192
_CONTENT_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


def image_type(data: bytes) -> str | None:
    """The content type of ``data`` when it decodes as an accepted image, else ``None``."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                if image.width * image.height > MAX_SCREENSHOT_PIXELS:
                    return None
                image.verify()
                return _CONTENT_TYPES.get(image.format or "")
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        SyntaxError,
        ValueError,
        Image.DecompressionBombWarning,
    ):
        return None


def screenshot_app(
    session: Session, project_id: uuid.UUID, app_id: uuid.UUID | None
) -> uuid.UUID | None:
    query = select(AppWorkspace.id).where(
        AppWorkspace.project_id == project_id,
        main_owned_clause(AppWorkspace.project_branch_id),
        col(AppWorkspace.archived_at).is_(None),
    )
    if app_id is not None:
        if session.exec(query.where(AppWorkspace.id == app_id)).first() is None:
            raise AppTemplateNotFound("Choose an available app from this project.")
        return app_id
    ids = session.exec(query.limit(2)).all()
    if len(ids) > 1:
        raise AppTemplateError("Select an app to manage its screenshots.")
    return ids[0] if ids else None


def require_publisher_reach(
    session: Session,
    project_id: uuid.UUID,
    *,
    actor_is_system_admin: bool,
    app_id: uuid.UUID | None = None,
) -> None:
    """Refuse a change that shows new images Lodge-wide without a system administrator."""
    if actor_is_system_admin:
        return
    session.exec(select(Project.id).where(Project.id == project_id).with_for_update()).one()
    app_id = screenshot_app(session, project_id, app_id)
    published = session.exec(
        select(AppTemplate.visibility)
        .where(AppTemplate.project_id == project_id, AppTemplate.source_app_id == app_id)
        .where(col(AppTemplate.archived_at).is_(None))
    ).first()
    if published == VISIBILITY_EVERYONE:
        raise AppTemplateForbidden(
            "This template is published for everyone, so only a system administrator can "
            "add or reorder its screenshots."
        )


def list_screenshots(
    session: Session, project_id: uuid.UUID, app_id: uuid.UUID | None = None
) -> list[AppTemplateScreenshot]:
    """The project's listing images in order."""
    app_id = screenshot_app(session, project_id, app_id)
    return list(
        session.exec(
            select(AppTemplateScreenshot)
            .where(
                AppTemplateScreenshot.project_id == project_id,
                AppTemplateScreenshot.source_app_id == app_id,
            )
            .order_by(col(AppTemplateScreenshot.position), col(AppTemplateScreenshot.created_at))
        ).all()
    )


def screenshots_by_app(
    session: Session, app_ids: set[uuid.UUID]
) -> dict[uuid.UUID, list[dict[str, str]]]:
    """Listing images of several template projects, across organizations, in order."""
    if not app_ids:
        return {}
    with tenant_scope(None):
        rows = session.exec(
            select(AppTemplateScreenshot)
            .where(col(AppTemplateScreenshot.source_app_id).in_(app_ids))
            .order_by(col(AppTemplateScreenshot.position), col(AppTemplateScreenshot.created_at))
        ).all()
    grouped: dict[uuid.UUID, list[dict[str, str]]] = {}
    for row in rows:
        if row.source_app_id is None:
            continue
        grouped.setdefault(row.source_app_id, []).append(screenshot_card(row))
    return grouped


def screenshot_card(row: AppTemplateScreenshot) -> dict[str, str]:
    return {"id": str(row.id), "content_type": row.content_type}


def add_screenshot(
    session: Session,
    project: Project,
    data: bytes,
    *,
    actor_id: uuid.UUID | None,
    app_id: uuid.UUID | None = None,
) -> AppTemplateScreenshot:
    """Store ``data`` as the project's last listing image. Does not commit.

    The caller has already refused anything over ``MAX_SCREENSHOT_BYTES``.
    """
    content_type = image_type(data)
    if content_type is None:
        raise AppTemplateError(
            "A screenshot must be a JPEG, PNG or WebP image of at most 8192 by 8192 pixels."
        )
    app_id = screenshot_app(session, project.id, app_id)
    _refuse_when_full(_count(session, project.id, app_id))
    screenshot_id = uuid.uuid4()
    object_key = f"app-template-screenshots/{project.id}/{screenshot_id}"
    row = AppTemplateScreenshot(
        id=screenshot_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_app_id=app_id,
        position=0,
        object_key=object_key,
        content_type=content_type,
        created_by=actor_id,
    )
    # The bytes are written before the project row is locked, so the lock is
    # held only for the count and the insert.
    with project_storage_scope(project.tenant_id, project.id):
        get_object_storage().put(object_key, data, content_type=content_type)
    try:
        # Holding the project row serializes concurrent adds, so the limit and
        # the positions hold.
        session.exec(select(Project.id).where(Project.id == project.id).with_for_update()).one()
        count, last = session.exec(
            select(func.count(), func.max(AppTemplateScreenshot.position)).where(
                AppTemplateScreenshot.project_id == project.id,
                AppTemplateScreenshot.source_app_id == app_id,
            )
        ).one()
        _refuse_when_full(count)
        row.position = (last + 1) if last is not None else 0
        session.add(row)
        session.flush()
    except Exception:
        delete_screenshot_bytes(row)
        raise
    return row


def _count(session: Session, project_id: uuid.UUID, app_id: uuid.UUID | None) -> int:
    return session.exec(
        select(func.count()).where(
            AppTemplateScreenshot.project_id == project_id,
            AppTemplateScreenshot.source_app_id == app_id,
        )
    ).one()


def _refuse_when_full(count: int) -> None:
    if count >= MAX_SCREENSHOTS:
        raise AppTemplateError(
            f"A template has at most {MAX_SCREENSHOTS} screenshots. Remove one to add another."
        )


def remove_screenshot(
    session: Session,
    project_id: uuid.UUID,
    screenshot_id: uuid.UUID,
    app_id: uuid.UUID | None = None,
) -> AppTemplateScreenshot:
    """Delete the row. Does not commit. The caller deletes the bytes after its commit."""
    row = project_screenshot(session, project_id, screenshot_id, app_id)
    session.delete(row)
    session.flush()
    return row


def delete_screenshot_bytes(row: AppTemplateScreenshot) -> None:
    """Remove a deleted screenshot's bytes. A failure leaves an unreferenced object, logged."""
    try:
        with project_storage_scope(row.tenant_id, row.project_id):
            get_object_storage().delete(row.object_key)
    except Exception:
        logger.exception("Could not delete app template screenshot %s", row.object_key)


def reorder_screenshots(
    session: Session,
    project_id: uuid.UUID,
    ordered_ids: list[uuid.UUID],
    app_id: uuid.UUID | None = None,
) -> list[AppTemplateScreenshot]:
    """Put the listing images in ``ordered_ids`` order, which names each exactly once."""
    rows = {row.id: row for row in list_screenshots(session, project_id, app_id)}
    if len(ordered_ids) != len(set(ordered_ids)) or set(ordered_ids) != set(rows):
        raise AppTemplateError("The new order must name each of the template's screenshots once.")
    for position, screenshot_id in enumerate(ordered_ids):
        rows[screenshot_id].position = position
        session.add(rows[screenshot_id])
    session.flush()
    return [rows[screenshot_id] for screenshot_id in ordered_ids]


def template_screenshot(
    session: Session, template: AppTemplate, screenshot_id: uuid.UUID
) -> AppTemplateScreenshot:
    """A listing image of ``template``, read across organizations.

    The caller has already found ``template`` installable into the reader's project.
    """
    with tenant_scope(None):
        row = session.get(AppTemplateScreenshot, screenshot_id)
        if (
            row is None
            or row.project_id != template.project_id
            or row.source_app_id != template.source_app_id
        ):
            raise AppTemplateNotFound("No screenshot with that id is on this template.")
        return row


def screenshot_bytes(row: AppTemplateScreenshot) -> bytes:
    with project_storage_scope(row.tenant_id, row.project_id):
        return get_object_storage().get(row.object_key)


def project_screenshot(
    session: Session,
    project_id: uuid.UUID,
    screenshot_id: uuid.UUID,
    app_id: uuid.UUID | None = None,
) -> AppTemplateScreenshot:
    """A listing image of a project the caller may read."""
    row = session.get(AppTemplateScreenshot, screenshot_id)
    if (
        row is None
        or row.project_id != project_id
        or row.source_app_id != screenshot_app(session, project_id, app_id)
    ):
        raise AppTemplateNotFound("No screenshot with that id is on this template.")
    return row
