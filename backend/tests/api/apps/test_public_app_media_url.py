"""Playback URLs for project audio and video through published apps.

A published app serves ``POST /projects/{project_id}/files/{file_id}/media-url``
at ``/api/public-apps/{token}/files/{file_id}/media-url`` under the same file
admission as the file's bytes, so a hosted app streams a video by byte range
instead of pulling the whole file through the app bridge. Redeeming the URL
repeats that admission on every range: a viewer who loses access, or a file
withheld from published apps, stops at the next range request.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, delete

from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_evidence import cite_entity_evidence_files
from backend.tests.api.access.test_public_app_organization_access import (
    _credential,
    _organization_app,
)
from backend.tests.api.apps.test_public_app_file_content import (
    _local_storage,  # noqa: F401  (autouse fixture: local object storage)
    _member_without_content_read,
    _upload_file,
    _viewer_member,
    acme_domain,  # noqa: F401  (fixture)
)
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _entity, _publish
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import define_dimension, restrict_entity, restrict_operation

pytestmark = pytest.mark.integration

VIDEO = bytes(range(256)) * 16  # 4096 distinguishable bytes


def _video(publisher: TestClient, project: Project, name: str = "short.mp4") -> uuid.UUID:
    return _upload_file(publisher, project, filename=name, data=VIDEO, content_type="video/mp4")


def _mint(
    visitor: TestClient, token: str, file_id: uuid.UUID, headers: dict[str, str] | None = None
):
    path = f"/api/public-apps/{token}/files/{file_id}/media-url"
    return visitor.post(path, json={}, headers=headers)


def _range(visitor: TestClient, url: str, span: str = "bytes=0-"):
    """Redeem as a media element does: the URL is the only credential."""
    return visitor.get(url, headers={"Range": span})


def test_organization_member_plays_a_project_video_by_range_and_manifest_advertises_route(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    acme_domain: None,  # noqa: F811
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)
    video_id = _video(publisher, project)
    headers = _credential(publisher, _viewer_member(db_session, project, admin_user), link)

    manifest = visitor.get(f"/api/public-apps/{link}", headers=headers)
    assert manifest.status_code == 200, manifest.text
    assert {
        "method": "POST",
        "path": "/files/{file_id}/media-url",
        "source_path": "/projects/{project_id}/files/{file_id}/media-url",
    } in manifest.json()["routes"]

    minted = _mint(visitor, link, video_id, headers)
    assert minted.status_code == 200, minted.text
    body = minted.json()
    assert body["content_type"] == "video/mp4"
    assert body["url"].startswith("/api/media/")

    opening = _range(visitor, body["url"])
    assert opening.status_code == 206, opening.text
    assert opening.content == VIDEO
    assert opening.headers["cache-control"] == "private, no-store"
    seek = _range(visitor, body["url"], "bytes=1000-1999")
    assert seek.status_code == 206
    assert seek.content == VIDEO[1000:2000]


def test_a_minted_url_stops_when_the_file_is_withheld_or_the_member_loses_access(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    acme_domain: None,  # noqa: F811
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)
    withheld_id = _video(publisher, project, "withheld.mp4")
    kept_id = _video(publisher, project, "kept.mp4")
    staff = _viewer_member(db_session, project, admin_user)
    headers = _credential(publisher, staff, link)

    withheld_url = _mint(visitor, link, withheld_id, headers).json()["url"]
    kept_url = _mint(visitor, link, kept_id, headers).json()["url"]
    assert _range(visitor, withheld_url).status_code == 206
    assert _range(visitor, kept_url).status_code == 206

    keys = define_dimension(db_session, project, "release_gate", ["approved"])
    restrict_operation(db_session, keys, "file", withheld_id, "embed", "approved")
    assert _range(visitor, withheld_url).status_code == 403
    assert _mint(visitor, link, withheld_id, headers).status_code == 404

    db_session.exec(
        delete(ProjectMember).where(
            col(ProjectMember.project_id) == project.id, col(ProjectMember.user_id) == staff.id
        )
    )
    db_session.commit()
    assert _range(visitor, kept_url).status_code == 403
    assert _mint(visitor, link, kept_id, headers).status_code == 404


def test_member_without_asset_read_content_plays_only_cited_videos(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    acme_domain: None,  # noqa: F811
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)
    uncited_id = _video(publisher, project, "uncited.mp4")
    cited_id = _video(publisher, project, "cited.mp4")
    entity = _entity(db_session, project, "Visible inspection")
    cite_entity_evidence_files(db_session, entity, [cited_id], actor_id=admin_user.id)
    db_session.commit()

    rep = _member_without_content_read(db_session, project, admin_user, "field_rep_media_test")
    headers = _credential(publisher, rep, link)

    assert _mint(visitor, link, uncited_id, headers).status_code == 404
    minted = _mint(visitor, link, cited_id, headers)
    assert minted.status_code == 200, minted.text
    assert _range(visitor, minted.json()["url"]).content == VIDEO


def test_anonymous_link_visitor_plays_only_videos_cited_on_readable_entities(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    uncited_id = _video(publisher, project, "uncited.mp4")
    open_id = _video(publisher, project, "open.mp4")
    restricted_id = _video(publisher, project, "restricted.mp4")
    still_id = _upload_file(publisher, project, filename="still.png")

    open_entity = _entity(db_session, project, "Public site")
    restricted_entity = _entity(db_session, project, "Private site")
    cite_entity_evidence_files(db_session, open_entity, [open_id, still_id], actor_id=admin_user.id)
    cite_entity_evidence_files(
        db_session, restricted_entity, [restricted_id], actor_id=admin_user.id
    )
    keys = define_dimension(db_session, project, "clearance", ["internal"])
    restrict_entity(db_session, keys, restricted_entity.id, "internal")
    db_session.commit()

    assert _mint(visitor, token, uncited_id).status_code == 404
    assert _mint(visitor, token, restricted_id).status_code == 404
    # An image is read through /content; only audio and video get a playback URL.
    assert _mint(visitor, token, still_id).status_code == 422

    minted = _mint(visitor, token, open_id)
    assert minted.status_code == 200, minted.text
    url = minted.json()["url"]
    assert _range(visitor, url).content == VIDEO

    restrict_entity(db_session, keys, open_entity.id, "internal")
    db_session.commit()
    assert _range(visitor, url).status_code == 403
