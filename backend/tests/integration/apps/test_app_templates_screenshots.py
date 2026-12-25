"""Store listing screenshots of app templates, and what a listing says the template includes.

Screenshots belong to the template project: its settings writers add, reorder
and remove them on Main, its members read them, and anyone the published
template is visible to reads them through the template. Only real JPEG, PNG
and WebP bytes are accepted, typed by their own signature.
"""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.app_templates import AppTemplateNotFound, installable_template
from backend.modules.app_templates.screenshots import (
    MAX_SCREENSHOTS,
    add_screenshot,
    image_type,
    screenshot_bytes,
    template_screenshot,
)
from backend.tests.integration.apps.test_app_templates_api import _bearer, add_member, publish
from backend.tests.integration.apps.test_app_templates_catalog import listed
from backend.tests.integration.apps.test_app_templates_catalog import project as org_project
from backend.tests.support.app_template_world import (
    TEMPLATE_NAME,
    build_builder_target,
    build_template_app,
    build_template_content,
)
from backend.tests.support.definition_copy_world import Org, make_org
from backend.tests.support.self_serve_signup import configure_self_serve_signup

pytestmark = pytest.mark.integration


@pytest.fixture
def template_project(db_session: Session, project: Project, admin_user: User) -> Project:
    build_template_content(db_session, Org(project.tenant_id, admin_user, project))
    db_session.commit()
    return project


@pytest.fixture
def target_project(db_session: Session, project: Project, admin_user: User) -> Project:
    target = Project(
        name="Builder project", description="", owner_id=admin_user.id, tenant_id=project.tenant_id
    )
    db_session.add(target)
    db_session.flush()
    build_builder_target(db_session, Org(project.tenant_id, admin_user, target))
    db_session.commit()
    return target


def encoded(fmt: str, size: tuple[int, int] = (8, 5)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (40, 90, 160)).save(buffer, format=fmt)
    return buffer.getvalue()


PNG = encoded("PNG")
JPEG = encoded("JPEG")
WEBP = encoded("WEBP")


def screenshots_url(template: Project) -> str:
    return f"/api/projects/{template.id}/app-template/screenshots"


def upload(client: TestClient, template: Project, data: bytes, **headers: str):
    return client.post(
        screenshots_url(template),
        content=data,
        headers={"Content-Type": "application/octet-stream", **headers},
    )


def test_image_type_decodes_the_image() -> None:
    assert image_type(PNG) == "image/png"
    assert image_type(JPEG) == "image/jpeg"
    assert image_type(WEBP) == "image/webp"
    assert image_type(b"<svg xmlns='http://www.w3.org/2000/svg'/>") is None
    assert image_type(encoded("GIF")) is None
    # A valid signature with nothing behind it is not an image.
    assert image_type(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32) is None
    # A small file that would decode to a huge image is refused.
    huge = io.BytesIO()
    Image.new("1", (9000, 8000)).save(huge, format="PNG")
    assert image_type(huge.getvalue()) is None


def test_add_reorder_read_and_remove_screenshots(
    admin_client: TestClient, template_project: Project, target_project: Project
) -> None:
    # Screenshots can be added before the project is published.
    first = upload(admin_client, template_project, PNG)
    assert first.status_code == 201, first.text
    assert first.json()["content_type"] == "image/png"
    second = upload(admin_client, template_project, JPEG).json()
    template_id = publish(admin_client, template_project).json()["id"]

    listing = admin_client.get(screenshots_url(template_project)).json()["screenshots"]
    assert [item["id"] for item in listing] == [first.json()["id"], second["id"]]

    reordered = admin_client.put(
        screenshots_url(template_project), json={"ids": [second["id"], first.json()["id"]]}
    )
    assert reordered.status_code == 200, reordered.text
    (entry,) = admin_client.get(
        "/api/app-templates", params={"project_id": str(target_project.id)}
    ).json()["templates"]
    assert [item["id"] for item in entry["screenshots"]] == [second["id"], first.json()["id"]]
    assert entry["contents"]["operation_types"] == ["Log touch", "Set follow up"]
    assert entry["contents"]["rules"] and entry["contents"]["pipelines"]

    image = admin_client.get(
        f"/api/app-templates/{template_id}/screenshots/{second['id']}",
        params={"project_id": str(target_project.id)},
    )
    assert image.status_code == 200
    assert image.content == JPEG
    assert image.headers["content-type"] == "image/jpeg"
    assert image.headers["x-content-type-options"] == "nosniff"
    own = admin_client.get(f"{screenshots_url(template_project)}/{first.json()['id']}")
    assert own.content == PNG
    # The id is the image's ETag, so a browser holding it gets no bytes again.
    cached = admin_client.get(
        f"{screenshots_url(template_project)}/{first.json()['id']}",
        headers={"If-None-Match": own.headers["etag"]},
    )
    assert cached.status_code == 304
    assert cached.content == b""

    removed = admin_client.delete(f"{screenshots_url(template_project)}/{second['id']}")
    assert removed.status_code == 204
    remaining = admin_client.get(screenshots_url(template_project)).json()["screenshots"]
    assert [item["id"] for item in remaining] == [first.json()["id"]]
    gone = admin_client.get(
        f"/api/app-templates/{template_id}/screenshots/{second['id']}",
        params={"project_id": str(target_project.id)},
    )
    assert gone.status_code == 404


def test_refuses_what_is_not_an_image_and_more_than_the_limit(
    admin_client: TestClient, template_project: Project
) -> None:
    # The declared type is ignored: these bytes are SVG markup, not a raster image.
    svg = upload(admin_client, template_project, b"<svg/>", **{"Content-Type": "image/png"})
    assert svg.status_code == 400
    assert "JPEG, PNG or WebP" in svg.json()["detail"]
    # An empty request has no body at all.
    assert upload(admin_client, template_project, b"").status_code == 422
    too_big = upload(admin_client, template_project, PNG + b"\x00" * (4 * 1024 * 1024))
    assert too_big.status_code == 413

    for _ in range(MAX_SCREENSHOTS):
        assert upload(admin_client, template_project, PNG).status_code == 201
    refused = upload(admin_client, template_project, PNG)
    assert refused.status_code == 400
    assert f"at most {MAX_SCREENSHOTS}" in refused.json()["detail"]

    ids = [
        item["id"]
        for item in admin_client.get(screenshots_url(template_project)).json()["screenshots"]
    ]
    assert (
        admin_client.put(screenshots_url(template_project), json={"ids": ids[1:]}).status_code
        == 400
    )
    duplicate = admin_client.put(
        screenshots_url(template_project), json={"ids": [ids[0], *ids[:-1]]}
    )
    assert duplicate.status_code == 400


def test_a_viewer_reads_screenshots_but_cannot_change_them(
    admin_client: TestClient,
    db_session: Session,
    normal_user: User,
    template_project: Project,
) -> None:
    added = upload(admin_client, template_project, PNG).json()
    add_member(db_session, template_project, normal_user, "viewer")
    viewer = {"Authorization": _bearer(normal_user)}

    assert admin_client.get(screenshots_url(template_project), headers=viewer).status_code == 200
    assert upload(admin_client, template_project, PNG, **viewer).status_code in (403, 404)
    reorder = admin_client.put(
        screenshots_url(template_project), json={"ids": [added["id"]]}, headers=viewer
    )
    assert reorder.status_code in (403, 404)
    delete = admin_client.delete(
        f"{screenshots_url(template_project)}/{added['id']}", headers=viewer
    )
    assert delete.status_code in (403, 404)


def test_only_a_system_administrator_changes_an_everyone_templates_images(
    admin_client: TestClient,
    db_session: Session,
    normal_user: User,
    template_project: Project,
) -> None:
    first = upload(admin_client, template_project, PNG).json()
    second = upload(admin_client, template_project, JPEG).json()
    add_member(db_session, template_project, normal_user, "admin")
    project_admin = {"Authorization": _bearer(normal_user)}

    # Within the organization a project admin manages them.
    assert upload(admin_client, template_project, WEBP, **project_admin).status_code == 201
    assert publish(admin_client, template_project, visibility="everyone").status_code == 200

    refused = upload(admin_client, template_project, PNG, **project_admin)
    assert refused.status_code == 403
    assert "system administrator" in refused.json()["detail"]
    reorder = admin_client.put(
        screenshots_url(template_project),
        json={"ids": [second["id"], first["id"]]},
        headers=project_admin,
    )
    assert reorder.status_code == 403
    # Removing one only shows less, so the project admin still may.
    removed = admin_client.delete(
        f"{screenshots_url(template_project)}/{first['id']}", headers=project_admin
    )
    assert removed.status_code == 204
    assert upload(admin_client, template_project, PNG).status_code == 201


def test_another_organization_sees_screenshots_only_of_an_everyone_template(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_self_serve_signup(monkeypatch)
    owner = make_org(db_session, "Owner")
    template = build_template_app(db_session, owner)
    with tenant_scope(owner.tenant_id):
        shot = add_screenshot(db_session, owner.project, PNG, actor_id=owner.user.id)
    stranger = make_org(db_session, "Stranger")
    target = org_project(db_session, stranger)

    with pytest.raises(AppTemplateNotFound):
        installable_template(db_session, template.row.id, target)

    template.row.visibility = "everyone"
    db_session.add(template.row)
    db_session.flush()
    card = listed(db_session, target)[TEMPLATE_NAME]
    assert [item["id"] for item in card["screenshots"]] == [str(shot.id)]
    found = template_screenshot(
        db_session, installable_template(db_session, template.row.id, target), shot.id
    )
    assert screenshot_bytes(found) == PNG


def test_a_screenshot_of_another_template_is_not_found(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_self_serve_signup(monkeypatch)
    owner = make_org(db_session, "Owner")
    template = build_template_app(db_session, owner, visibility="everyone")
    other = make_org(db_session, "Other")
    with tenant_scope(other.tenant_id):
        foreign = add_screenshot(db_session, other.project, PNG, actor_id=other.user.id)
    with pytest.raises(AppTemplateNotFound):
        template_screenshot(db_session, template.row, foreign.id)
