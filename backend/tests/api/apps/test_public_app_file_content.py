"""Governed project file byte reads through published apps.

A published app serves ``GET /projects/{project_id}/files/{file_id}/content`` at
``/api/public-apps/{token}/files/{file_id}/content`` without widening access:

- A verified Lodge member whose live project authority on the file's project
  grants ``asset.read.content`` reads permitted project files (subject to RLS,
  ``embed`` disclosure, and export controls).
- An anonymous visitor, guest, or Lodge member whose live role omits
  ``asset.read.content`` cannot read arbitrary project files; they read only a
  file they uploaded directly or one cited as media evidence on a readable,
  ``embed``-admitted entity.
- A file withheld from published apps (``embed``) is hidden from every viewer.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_evidence import cite_entity_evidence_files
from backend.modules.permissions.role_definitions import create_role
from backend.modules.permissions.role_lookup import role_row_for_key
from backend.tests.api.access.test_public_app_organization_access import (
    DOMAIN,
    _credential,
    _lodge,
    _member,
    _organization_app,
)
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _entity, _publish
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration

PNG_BYTES = b"\x89PNG\r\n\x1a\nfake-png-payload"
JSON_BYTES = b'{"ok": true, "rows": 3}'
BIN_BYTES = b"\x00\x01\x02opaque-binary"


@pytest.fixture(autouse=True)
def _local_storage(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    monkeypatch.setattr(
        "backend.modules.tenants.settings.get_effective_tenant_quota",
        lambda *_args, **_kwargs: None,
    )


@pytest.fixture
def acme_domain(db_session: Session) -> None:
    from backend.enterprise.tenants.domains import add_domain

    add_domain(db_session, tenant_id=DEFAULT_TEST_TENANT_ID, domain=DOMAIN, verified=True)
    db_session.commit()


def _upload_file(
    client: TestClient,
    project: Project,
    *,
    filename: str = "chart.png",
    data: bytes = PNG_BYTES,
    content_type: str = "image/png",
    headers: dict[str, str] | None = None,
) -> uuid.UUID:
    response = client.post(
        f"/api/projects/{project.id}/files/upload",
        files={"file": (filename, data, content_type)},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return uuid.UUID(response.json()["id"])


def _add_project_member(
    session: Session,
    project: Project,
    user: User,
    *,
    role_id: uuid.UUID,
    added_by: User,
) -> None:
    session.add(
        ProjectMember(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=user.id,
            role_id=role_id,
            added_by=added_by.id,
        )
    )
    session.commit()


def _viewer_member(db_session: Session, project: Project, admin_user: User) -> User:
    """A tenant member holding the project's stock viewer role."""
    staff = _member(db_session)
    viewer_role = role_row_for_key(
        db_session, key="viewer", tenant_id=project.tenant_id, project_id=project.id
    )
    _add_project_member(db_session, project, staff, role_id=viewer_role.id, added_by=admin_user)
    return staff


def _member_without_content_read(
    db_session: Session, project: Project, admin_user: User, role_key: str
) -> User:
    """A project member whose role reads records but omits ``asset.read.content``."""
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        key=role_key,
        name="Field Rep",
        capabilities=["project.read", "ontology.data.read"],
        actor_capabilities=frozenset(KNOWN_CAPABILITIES),
    )
    db_session.commit()
    member = _member(db_session)
    _add_project_member(db_session, project, member, role_id=role.id, added_by=admin_user)
    return member


def test_organization_member_with_content_access_reads_project_files_and_manifest_advertises_route(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)

    png_id = _upload_file(publisher, project, filename="preview.png", data=PNG_BYTES)
    json_id = _upload_file(
        publisher,
        project,
        filename="metrics.json",
        data=JSON_BYTES,
        content_type="application/json",
    )
    bin_id = _upload_file(
        publisher,
        project,
        filename="archive.bin",
        data=BIN_BYTES,
        content_type="application/octet-stream",
    )

    staff = _viewer_member(db_session, project, admin_user)
    headers = _credential(publisher, staff, link)

    manifest = visitor.get(f"/api/public-apps/{link}", headers=headers)
    assert manifest.status_code == 200, manifest.text
    assert {
        "method": "GET",
        "path": "/files/{file_id}/content",
        "source_path": "/projects/{project_id}/files/{file_id}/content",
    } in manifest.json()["routes"]

    png_response = visitor.get(f"/api/public-apps/{link}/files/{png_id}/content", headers=headers)
    assert png_response.status_code == 200, png_response.text
    assert png_response.content == PNG_BYTES
    assert png_response.headers["content-type"].startswith("image/png")
    assert "no-store" in png_response.headers["cache-control"]

    json_response = visitor.get(f"/api/public-apps/{link}/files/{json_id}/content", headers=headers)
    assert json_response.status_code == 200, json_response.text
    assert json_response.content == JSON_BYTES

    bin_response = visitor.get(f"/api/public-apps/{link}/files/{bin_id}/content", headers=headers)
    assert bin_response.status_code == 200, bin_response.text
    assert bin_response.content == BIN_BYTES


def test_embed_withheld_file_is_hidden_even_from_organization_member(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)
    file_id = _upload_file(publisher, project, filename="internal.png")

    staff = _viewer_member(db_session, project, admin_user)
    headers = _credential(publisher, staff, link)

    # Readable before withholding from published apps.
    assert (
        visitor.get(f"/api/public-apps/{link}/files/{file_id}/content", headers=headers).status_code
        == 200
    )

    keys = define_dimension(db_session, project, "release_gate", ["approved"])
    restrict_operation(db_session, keys, "file", file_id, "embed", "approved")

    assert (
        visitor.get(f"/api/public-apps/{link}/files/{file_id}/content", headers=headers).status_code
        == 404
    )


def test_organization_member_without_asset_read_content_cannot_read_uncited_files(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)

    uncited_id = _upload_file(publisher, project, filename="secret.png")
    cited_id = _upload_file(publisher, project, filename="evidence.png")
    open_entity = _entity(db_session, project, "Visible inspection")
    cite_entity_evidence_files(db_session, open_entity, [cited_id], actor_id=admin_user.id)
    db_session.commit()

    # Member whose project role intentionally omits asset.read.content.
    rep = _member_without_content_read(db_session, project, admin_user, "field_rep_public_test")

    # Tenant member with no project membership at all.
    outsider = _member(db_session)

    for person in (rep, outsider):
        headers = _credential(publisher, person, link)
        assert (
            visitor.get(
                f"/api/public-apps/{link}/files/{uncited_id}/content", headers=headers
            ).status_code
            == 404
        )
        cited_resp = visitor.get(
            f"/api/public-apps/{link}/files/{cited_id}/content", headers=headers
        )
        assert cited_resp.status_code == 200, cited_resp.text
        assert cited_resp.content == PNG_BYTES


def test_anonymous_link_visitor_reads_only_evidence_files_on_readable_entities(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace = _app_workspace(publisher, project)
    token = _publish(publisher, workspace)["token"]

    uncited_id = _upload_file(publisher, project, filename="uncited.png")
    public_cited_id = _upload_file(publisher, project, filename="public-evidence.png")
    restricted_cited_id = _upload_file(publisher, project, filename="restricted-evidence.png")

    public_entity = _entity(db_session, project, "Public site")
    restricted_entity = _entity(db_session, project, "Private site")
    cite_entity_evidence_files(db_session, public_entity, [public_cited_id], actor_id=admin_user.id)
    cite_entity_evidence_files(
        db_session, restricted_entity, [restricted_cited_id], actor_id=admin_user.id
    )
    keys = define_dimension(db_session, project, "clearance", ["internal"])
    restrict_entity(db_session, keys, restricted_entity.id, "internal")
    db_session.commit()

    # Uncited project file is never exposed to anonymous link visitors.
    assert visitor.get(f"/api/public-apps/{token}/files/{uncited_id}/content").status_code == 404

    # Media evidence cited on a restricted entity stays hidden.
    assert (
        visitor.get(f"/api/public-apps/{token}/files/{restricted_cited_id}/content").status_code
        == 404
    )

    # Inline media evidence cited on an open entity is readable.
    ok = visitor.get(f"/api/public-apps/{token}/files/{public_cited_id}/content")
    assert ok.status_code == 200, ok.text
    assert ok.content == PNG_BYTES
    assert "no-store" in ok.headers["cache-control"]

    # Withholding the file itself from embed hides it even though its citing entity is open.
    restrict_operation(db_session, keys, "file", public_cited_id, "embed", "internal")
    assert (
        visitor.get(f"/api/public-apps/{token}/files/{public_cited_id}/content").status_code == 404
    )


def test_non_member_cannot_read_uncited_file_in_another_project(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)
    file_id = _upload_file(publisher, project, filename="home.png")

    other = Project(
        name="Unapproved project",
        tenant_id=project.tenant_id,
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    db_session.refresh(other)
    other_file_id = _upload_file(publisher, other, filename="foreign.png")

    staff = _viewer_member(db_session, project, admin_user)
    headers = _credential(publisher, staff, link)

    # Unapproved project_id query parameter is refused with uniform 404.
    assert (
        visitor.get(
            f"/api/public-apps/{link}/files/{other_file_id}/content",
            params={"project_id": str(other.id)},
            headers=headers,
        ).status_code
        == 404
    )
    # Home project file still works.
    assert (
        visitor.get(f"/api/public-apps/{link}/files/{file_id}/content", headers=headers).status_code
        == 200
    )
    # Sanity check: direct upload by a member without content role is readable by that uploader.
    uploader = _member(db_session)
    rep_role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="rep_uploader_test",
        name="Rep Uploader",
        capabilities=["project.read", "asset.upload"],
        actor_capabilities=frozenset(KNOWN_CAPABILITIES),
    )
    db_session.commit()
    _add_project_member(db_session, project, uploader, role_id=rep_role.id, added_by=admin_user)
    own_id = _upload_file(
        publisher,
        project,
        filename="own.png",
        headers={**_lodge(uploader), "X-Tenant-Id": str(DEFAULT_TEST_TENANT_ID)},
    )
    # Verify the file row exists before reading through the hosted app.
    assert db_session.get(FileAsset, own_id) is not None
    own_headers = _credential(publisher, uploader, link)
    own_resp = visitor.get(f"/api/public-apps/{link}/files/{own_id}/content", headers=own_headers)
    assert own_resp.status_code == 200, own_resp.text
    assert own_resp.content == PNG_BYTES
    # Unrelated member with no role cannot read the uploader's uncited file.
    stranger = _member(db_session)
    grant_principal(
        db_session,
        define_dimension(db_session, project, "noop", ["a"]),
        AccessPrincipal("user", str(stranger.id)),
        "a",
    )
    assert (
        visitor.get(
            f"/api/public-apps/{link}/files/{own_id}/content",
            headers=_credential(publisher, stranger, link),
        ).status_code
        == 404
    )
