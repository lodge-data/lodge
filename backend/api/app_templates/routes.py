"""App template routes: list installable templates, publish, unpublish, install and screenshots.

Publishing and unpublishing need ``project.settings.write`` on the template
project, and ``everyone`` visibility a system administrator. Installing needs
``app.write`` on the target plus the create authority of every kind the
install creates, checked after the plan decides what that is and before
anything is written. Publishing and installing run on Main only.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Response, status

from backend.api.app_templates.guards import (
    refuse,
    require_create_authority,
    require_main,
    target_project,
)
from backend.api.app_templates.review import package_review
from backend.api.app_templates.schemas import (
    AppTemplateCard,
    AppTemplateInstallResult,
    AppTemplateList,
    AppTemplatePublish,
    InstallableAppTemplate,
    PackageRequest,
    PackageReview,
    TemplateScreenshot,
    TemplateScreenshotList,
    TemplateScreenshotOrder,
)
from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.system_admin import is_system_admin_user
from backend.models.app_templates import AppTemplateScreenshot
from backend.modules.app_templates import (
    AppTemplateError,
    AppTemplateNotFound,
    InstallBindings,
    active_template,
    execute_install,
    installable_template,
    list_installable,
    plan_install,
    publish_template,
    template_card,
    unpublish_template,
)
from backend.modules.app_templates.screenshots import (
    MAX_SCREENSHOT_BYTES,
    add_screenshot,
    delete_screenshot_bytes,
    list_screenshots,
    project_screenshot,
    remove_screenshot,
    reorder_screenshots,
    require_publisher_reach,
    screenshot_bytes,
    screenshot_card,
    template_screenshot,
)
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle_events import publish_asset_created

router = APIRouter(tags=["app-templates"])


@router.get("/app-templates", response_model=AppTemplateList)
def list_app_templates(
    project_id: uuid.UUID = Query(..., description="The project to install into."),
    user: AuthUser = Depends(get_current_user),
) -> AppTemplateList:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.read")
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        project = target_project(session, project_id)
        try:
            listing = list_installable(session, project)
        except (AppTemplateError, AppTemplateNotFound) as exc:
            refuse(exc)
        return AppTemplateList(
            templates=[InstallableAppTemplate.model_validate(item) for item in listing]
        )


@router.get("/projects/{project_id}/app-template", response_model=AppTemplateCard)
def get_project_app_template(
    project_id: uuid.UUID,
    app_id: uuid.UUID | None = None,
    user: AuthUser = Depends(get_current_user),
) -> AppTemplateCard:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.read")
        try:
            row = active_template(session, project_id, app_id)
        except AppTemplateError as exc:
            refuse(exc)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="This project is not published as an app template.",
            )
        return AppTemplateCard.model_validate(template_card(row))


@router.post("/projects/{project_id}/app-template/review", response_model=PackageReview)
def review_app_template(
    project_id: uuid.UUID, body: PackageRequest, user: AuthUser = Depends(get_current_user)
) -> PackageReview:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.settings.write")
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        require_main("review an app template")
        project = target_project(session, project_id)
        try:
            return package_review(session, project, body)
        except (AppTemplateError, AppTemplateNotFound) as exc:
            refuse(exc)


@router.post("/projects/{project_id}/app-template", response_model=AppTemplateCard)
def publish_app_template(
    project_id: uuid.UUID,
    body: AppTemplatePublish,
    user: AuthUser = Depends(get_current_user),
) -> AppTemplateCard:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.settings.write")
        # Publishing hands the project's definitions to other projects to read.
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        require_main("publish an app template")
        project = target_project(session, project_id)
        try:
            row = publish_template(
                session,
                project=project,
                app_id=body.app_id,
                additional=body.additional,
                reviewed_snapshot=body.reviewed_snapshot,
                name=body.name,
                description=body.description,
                visibility=body.visibility,
                category=body.category,
                actor_id=parse_actor(user),
                actor_is_system_admin=is_system_admin_user(user),
            )
        except (AppTemplateError, AppTemplateNotFound) as exc:
            session.rollback()
            refuse(exc)
        session.commit()
        session.refresh(row)
        return AppTemplateCard.model_validate(template_card(row))


@router.delete("/projects/{project_id}/app-template", status_code=status.HTTP_204_NO_CONTENT)
def unpublish_app_template(
    project_id: uuid.UUID,
    app_id: uuid.UUID | None = None,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.settings.write")
        require_main("unpublish an app template")
        try:
            unpublish_template(session, project_id, app_id)
        except (AppTemplateError, AppTemplateNotFound) as exc:
            session.rollback()
            refuse(exc)
        session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/projects/{project_id}/app-templates/{template_id}/install",
    response_model=AppTemplateInstallResult,
    status_code=status.HTTP_201_CREATED,
)
def install_app_template(
    project_id: uuid.UUID,
    template_id: uuid.UUID,
    body: InstallBindings,
    user: AuthUser = Depends(get_current_user),
) -> AppTemplateInstallResult:
    with get_session() as session:
        authz = verify_project_capability(session, project_id, user, "app.write")
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        require_main("install an app template")
        project = target_project(session, project_id)
        actor_id = parse_actor(user)
        try:
            row = installable_template(session, template_id, project)
            plan = plan_install(session, template_row=row, target=project, request=body)
            require_create_authority(
                authz, user, project, plan.created_counts(), action="Installing this template"
            )
            install = execute_install(session, plan, actor_id)
        except (AppTemplateError, AppTemplateNotFound) as exc:
            session.rollback()
            refuse(exc)
        except HTTPException:
            session.rollback()
            raise
        publish_asset_created(
            session,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=uuid.UUID(install.report["app_workspace_id"]),
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            payload={
                "name": plan.app.label,
                "app_template_id": str(row.id),
                "template_project_id": str(row.project_id),
                "install_id": str(install.id),
            },
        )
        report = dict(install.report)
        session.commit()
        return AppTemplateInstallResult.model_validate(report)


def _screenshot_list(rows: list[AppTemplateScreenshot]) -> TemplateScreenshotList:
    return TemplateScreenshotList(
        screenshots=[TemplateScreenshot.model_validate(screenshot_card(row)) for row in rows]
    )


def _image_response(row: AppTemplateScreenshot, if_none_match: str | None) -> Response:
    # A screenshot id names one image forever: replacing one adds a new id. So
    # the id is the ETag, and a browser holding it needs no bytes.
    etag = f'"{row.id}"'
    cache = {"ETag": etag, "Cache-Control": "private, max-age=86400, immutable"}
    if if_none_match == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=cache)
    try:
        data = screenshot_bytes(row)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="The screenshot's image is missing."
        ) from exc
    return Response(
        content=data,
        media_type=row.content_type,
        headers={
            **cache,
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )


@router.get(
    "/projects/{project_id}/app-template/screenshots", response_model=TemplateScreenshotList
)
def list_app_template_screenshots(
    project_id: uuid.UUID,
    app_id: uuid.UUID | None = None,
    user: AuthUser = Depends(get_current_user),
) -> TemplateScreenshotList:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.read")
        try:
            return _screenshot_list(list_screenshots(session, project_id, app_id))
        except (AppTemplateError, AppTemplateNotFound) as exc:
            refuse(exc)


@router.post(
    "/projects/{project_id}/app-template/screenshots",
    response_model=TemplateScreenshot,
    status_code=status.HTTP_201_CREATED,
)
def add_app_template_screenshot(
    project_id: uuid.UUID,
    image: bytes = Body(
        ...,
        media_type="application/octet-stream",
        description="The image bytes: JPEG, PNG or WebP, at most 4 MB.",
    ),
    app_id: uuid.UUID | None = None,
    user: AuthUser = Depends(get_current_user),
) -> TemplateScreenshot:
    if len(image) > MAX_SCREENSHOT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="A screenshot is at most 4 MB.",
        )
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.settings.write")
        # A screenshot hands an image to whoever can install the template.
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        require_main("change an app template's screenshots")
        project = target_project(session, project_id)
        try:
            require_publisher_reach(
                session, project_id, app_id=app_id, actor_is_system_admin=is_system_admin_user(user)
            )
            row = add_screenshot(session, project, image, app_id=app_id, actor_id=parse_actor(user))
        except (AppTemplateError, AppTemplateNotFound) as exc:
            session.rollback()
            refuse(exc)
        session.commit()
        return TemplateScreenshot.model_validate(screenshot_card(row))


@router.put(
    "/projects/{project_id}/app-template/screenshots", response_model=TemplateScreenshotList
)
def reorder_app_template_screenshots(
    project_id: uuid.UUID,
    body: TemplateScreenshotOrder,
    app_id: uuid.UUID | None = None,
    user: AuthUser = Depends(get_current_user),
) -> TemplateScreenshotList:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.settings.write")
        require_main("change an app template's screenshots")
        try:
            require_publisher_reach(
                session, project_id, app_id=app_id, actor_is_system_admin=is_system_admin_user(user)
            )
            rows = reorder_screenshots(session, project_id, body.ids, app_id)
        except (AppTemplateError, AppTemplateNotFound) as exc:
            session.rollback()
            refuse(exc)
        session.commit()
        return _screenshot_list(rows)


@router.delete(
    "/projects/{project_id}/app-template/screenshots/{screenshot_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_app_template_screenshot(
    project_id: uuid.UUID,
    screenshot_id: uuid.UUID,
    app_id: uuid.UUID | None = None,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.settings.write")
        require_main("change an app template's screenshots")
        try:
            row = remove_screenshot(session, project_id, screenshot_id, app_id)
        except (AppTemplateError, AppTemplateNotFound) as exc:
            session.rollback()
            refuse(exc)
        session.commit()
    delete_screenshot_bytes(row)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/projects/{project_id}/app-template/screenshots/{screenshot_id}")
def get_app_template_screenshot(
    project_id: uuid.UUID,
    screenshot_id: uuid.UUID,
    if_none_match: str | None = Header(default=None),
    app_id: uuid.UUID | None = None,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.read")
        try:
            row = project_screenshot(session, project_id, screenshot_id, app_id)
        except (AppTemplateError, AppTemplateNotFound) as exc:
            refuse(exc)
        session.expunge(row)
    return _image_response(row, if_none_match)


@router.get("/app-templates/{template_id}/screenshots/{screenshot_id}")
def get_installable_template_screenshot(
    template_id: uuid.UUID,
    screenshot_id: uuid.UUID,
    project_id: uuid.UUID = Query(..., description="The project the template would install into."),
    if_none_match: str | None = Header(default=None),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.read")
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        project = target_project(session, project_id)
        try:
            template = installable_template(session, template_id, project)
            row = template_screenshot(session, template, screenshot_id)
        except (AppTemplateError, AppTemplateNotFound) as exc:
            refuse(exc)
        session.expunge(row)
    return _image_response(row, if_none_match)
