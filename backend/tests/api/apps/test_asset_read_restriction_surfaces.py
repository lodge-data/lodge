"""A read-restricted asset disappears from every surface that lists or references it.

The asset's own row carries the restriction, so row-level security decides:
Home, the Library, tags, pins, activity and comments show it only to people
who hold the keys. A write-only restriction leaves every read in place and
refuses the metadata changes that hang off the asset.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.asset_capability import EDITORS_ONLY
from backend.core.auth.tokens import issue_token_pair
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.assets.comments import AssetComment
from backend.models.assets.materializations import AssetMaterialization
from backend.models.assets.tags import AssetTag
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.asset_pins import ProjectAssetPin
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.permissions import add_member
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_operation,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _headers(user: User) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {issue_token_pair(user).access_token}",
        "X-Tenant-Id": str(DEFAULT_TEST_TENANT_ID),
    }


def _member(session: Session, project: Project, user: User, role: str = "editor") -> None:
    user.tenant_id = project.tenant_id
    session.add(user)
    add_member(session, project_id=project.id, user_id=user.id, role=role)
    session.commit()


def _document(session: Session, project: Project, title: str) -> Document:
    row = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title=title,
        source_path=f"/surfaces/{title}",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    # Place the new asset in the Library root as its commit would.
    session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    session.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    return row


def _references(session: Session, project: Project, author: User, document: Document) -> None:
    """Tag, pin, comment, event and materialization rows that point at ``document``."""
    with owner_role(session):
        session.add_all(
            [
                AssetTag(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    asset_kind="document",
                    asset_id=document.id,
                    label=f"label-{document.title}",
                ),
                ProjectAssetPin(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    asset_kind="document",
                    asset_id=document.id,
                ),
                AssetComment(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    asset_kind="document",
                    asset_id=document.id,
                    author_id=author.id,
                    body=f"About {document.title}",
                ),
                DomainEvent(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    verb="asset.tag.added",
                    asset_kind="document",
                    asset_id=document.id,
                    payload={"label": f"label-{document.title}"},
                ),
                AssetMaterialization(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    asset_kind="document",
                    asset_id=document.id,
                ),
            ]
        )
        session.flush()
    session.commit()


def _surfaces(client: TestClient, project: Project, user: User) -> dict[str, set[str]]:
    """Every document id each surface shows ``user``."""
    headers = _headers(user)
    base = f"/api/projects/{project.id}"

    def ok(path: str, **params) -> object:
        response = client.get(path, params=params, headers=headers)
        assert response.status_code == 200, (path, response.text)
        return response.json()

    home = ok(f"{base}/workspace", kind="document")
    library = ok(f"{base}/library/folders/root/children")
    tags = ok(f"{base}/tags")
    labels = ok(f"{base}/tags/labels")
    pins = ok(f"{base}/pins")
    pinned = ok(f"{base}/pins/descriptors")
    activity = ok(f"{base}/activity")
    home_feed = ok(f"{base}/activity/home")
    counts = ok(f"{base}/comments/counts")
    return {
        "home": {row["id"] for row in home["assets"]},
        "home_total": {str(home["total"])},
        "library": {row["id"] for row in library["items"] if row["type"] == "document"},
        "tags": {row["asset_id"] for row in tags},
        "labels": set(labels),
        "pins": {row["asset_id"] for row in pins},
        "pinned": {row["id"] for row in pinned},
        "activity": {row["asset_id"] for row in activity["entries"] if row["asset_id"]},
        "home_feed": {row["id"].split(":")[0] for row in home_feed["entries"]},
        "home_feed_count": {str(len(home_feed["entries"]))},
        "comments": {row["asset_id"] for row in counts},
    }


def test_read_restricted_asset_is_hidden_from_every_listing_until_entitled(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    _member(db_session, project, normal_user)
    open_doc = _document(db_session, project, "Open")
    staff_doc = _document(db_session, project, "Staff")
    for document in (open_doc, staff_doc):
        _references(db_session, project, admin_user, document)
    # The restriction hides the row from this session too, so read the ids first.
    open_id, staff_id = str(open_doc.id), str(staff_doc.id)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "documents", staff_doc.id, "staff")
    db_session.commit()

    hidden = _surfaces(client, project, normal_user)
    for surface in ("home", "library", "tags", "pins", "pinned", "activity", "comments"):
        assert hidden[surface] == {open_id}, surface
    assert hidden["home_total"] == {"1"}
    assert hidden["labels"] == {"label-Open"}
    assert hidden["home_feed_count"] == {"2"}  # one event and one materialization
    refused = client.get(f"/api/assets/document/{staff_id}/activity", headers=_headers(normal_user))
    assert refused.status_code == 404

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    shown = _surfaces(client, project, normal_user)
    for surface in ("home", "library", "tags", "pins", "pinned", "activity", "comments"):
        assert shown[surface] == {open_id, staff_id}, surface
    assert shown["home_total"] == {"2"}
    assert shown["labels"] == {"label-Open", "label-Staff"}
    assert shown["home_feed_count"] == {"4"}
    entitled = client.get(
        f"/api/assets/document/{staff_id}/activity", headers=_headers(normal_user)
    )
    assert entitled.status_code == 200, entitled.text


def test_read_restricted_workspaces_are_absent_from_their_own_listings(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    _member(db_session, project, normal_user)
    apps = []
    for name in ("Open app", "Staff app"):
        app = AppWorkspace(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            source_files={},
            source_directories=[],
            dependencies={},
            created_by=admin_user.id,
        )
        db_session.add(app)
        db_session.flush()
        apps.append(app.id)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "app_workspaces", apps[1], "staff")
    db_session.commit()

    def listed() -> list[str]:
        response = client.get(
            "/api/app-workspaces",
            params={"project_id": str(project.id)},
            headers=_headers(normal_user),
        )
        assert response.status_code == 200, response.text
        return sorted(row["name"] for row in response.json())

    assert listed() == ["Open app"]
    detail = client.get(f"/api/app-workspaces/{apps[1]}", headers=_headers(normal_user))
    assert detail.status_code == 404
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    assert listed() == ["Open app", "Staff app"]


def test_write_only_restriction_refuses_metadata_changes_but_keeps_reads(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    _member(db_session, project, normal_user)
    document = _document(db_session, project, "Locked")
    defined = define_dimension(db_session, project, "team", ["editors"])
    restrict_operation(db_session, defined, "document", document.id, "write", "editors")
    db_session.commit()
    headers = _headers(normal_user)
    base = f"/api/projects/{project.id}"

    def tag():
        return client.post(
            f"{base}/tags",
            json={"asset_kind": "document", "asset_id": str(document.id), "label": "flagged"},
            headers=headers,
        )

    def pin():
        return client.post(
            f"{base}/pins",
            json={"asset_kind": "document", "asset_id": str(document.id)},
            headers=headers,
        )

    root = client.get(f"{base}/library/folders/root/children", headers=headers).json()
    destination = client.post(f"{base}/library/folders", json={"name": "Moved"}, headers=headers)
    assert destination.status_code == 201, destination.text

    def move():
        return client.post(
            f"{base}/library/move/preview",
            json={
                "items": [{"type": "document", "id": str(document.id)}],
                "destination_id": destination.json()["id"],
            },
            headers=headers,
        )

    assert [item["id"] for item in root["items"] if item["type"] == "document"] == [
        str(document.id)
    ]
    assert (
        client.get(f"/api/assets/document/{document.id}/activity", headers=headers).status_code
        == 200
    )
    # They can read it, so the refusal says why instead of hiding the document.
    for change in (tag, pin, move):
        refused = change()
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"] == EDITORS_ONLY

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "editors")
    db_session.commit()
    assert tag().status_code == 201, tag().text
    assert pin().status_code == 201
    assert move().status_code == 200


def test_archived_restore_list_omits_assets_the_caller_may_not_write(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    from backend.models.base import utcnow

    archived = [_document(db_session, project, name) for name in ("Restorable", "Locked")]
    for row in archived:
        row.archived_at = utcnow()
        db_session.add(row)
    defined = define_dimension(db_session, project, "team", ["editors"])
    restrict_operation(db_session, defined, "document", archived[1].id, "write", "editors")
    db_session.commit()

    def listed() -> set[uuid.UUID]:
        response = client.get(
            "/api/admin/dr/asset-restore/archived",
            params={"kind": "document"},
            headers=_headers(admin_user),
        )
        assert response.status_code == 200, response.text
        return {uuid.UUID(row["asset_id"]) for row in response.json()["rows"]}

    assert listed() == {archived[0].id}
    grant_principal(db_session, defined, AccessPrincipal("user", str(admin_user.id)), "editors")
    db_session.commit()
    assert listed() == {archived[0].id, archived[1].id}
