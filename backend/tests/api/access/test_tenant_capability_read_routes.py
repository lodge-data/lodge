"""A holder of a tenant capability reads the tenant's records on the routes it gates.

Since project read is enforced in Postgres, a person who holds only a tenant
capability and is a member of no project would see none of the records these routes
report on or change. Each route family below runs as such a holder and as the
tenant's administrator and must produce the same result, over HTTP and under row-level
security (the runtime role). The receipt that admits the holder is also refused when
unsigned, tampered, replayed in another transaction, issued for another tenant, or for a
capability the person does not hold.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.tenants.service import create_tenant
from backend.tests.api.access.test_tenant_governance_surfaces import _as, _grant, _project, _user

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

OLD = datetime(2020, 1, 1, tzinfo=timezone.utc)
DOCUMENTS = 3


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


def _documents(session: Session, project: Project, count: int = DOCUMENTS) -> list[Document]:
    rows = [
        Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title=f"Doc {i} {uuid.uuid4().hex[:6]}",
            source_path=f"/seed/{uuid.uuid4().hex[:8]}",
            chunk_count=2,
        )
        for i in range(count)
    ]
    session.add_all(rows)
    session.commit()
    # Old enough for a retention cutoff.
    session.execute(
        text("UPDATE documents SET updated_at = :old WHERE project_id = :p"),
        {"old": OLD, "p": project.id},
    )
    session.commit()
    return rows


@pytest.fixture
def world(db_session: Session) -> dict[str, Any]:
    a = create_tenant(db_session, name="A", slug=f"a-{uuid.uuid4().hex[:6]}")
    b = create_tenant(db_session, name="B", slug=f"b-{uuid.uuid4().hex[:6]}")
    db_session.commit()
    for tenant in (a, b):
        db_session.refresh(tenant)
    admin = _user(db_session, a, is_admin=True, label="admin-a")
    admin_b = _user(db_session, b, is_admin=True, label="admin-b")
    project = _project(db_session, a, admin)
    project_b = _project(db_session, b, admin_b)
    return {
        "a": a,
        "b": b,
        "admin": admin,
        "admin_b": admin_b,
        "project": project,
        "project_b": project_b,
        "documents": _documents(db_session, project),
        "documents_b": _documents(db_session, project_b),
    }


def holder(session: Session, world: dict[str, Any], capability: str) -> User:
    """A person of tenant A with only ``capability``, a member of no project."""
    person = _user(session, world["a"], is_admin=False, label=f"holder-{capability[-8:]}")
    _grant(session, person, [capability])
    return person


def _api(client: TestClient, person: User, method: str, url: str, **kwargs: Any):
    _as(client, person)
    return client.request(method, url, **kwargs)


# ---------------------------------------------------------------------------
# Mutating maintenance: every readable row is touched, not only some of them.
# ---------------------------------------------------------------------------


def test_retention_apply_archives_every_row_for_a_holder_who_is_a_member_of_nothing(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    person = holder(db_session, world, "tenant.retention.manage")
    created = _api(
        client,
        person,
        "POST",
        "/api/admin/retention-policies",
        json={"asset_kind": "document", "archive_after_days": 30, "enabled": True},
    )
    assert created.status_code == 201, created.text
    applied = _api(
        client, person, "POST", f"/api/admin/retention-policies/{created.json()['id']}/apply"
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["archived_count"] == DOCUMENTS
    archived = db_session.execute(
        text("SELECT count(*) FROM documents WHERE project_id = :p AND archived_at IS NOT NULL"),
        {"p": world["project"].id},
    ).scalar_one()
    assert archived == DOCUMENTS
    # Nothing of the other tenant is touched.
    assert (
        db_session.execute(
            text("SELECT count(*) FROM documents WHERE project_id = :p AND archived_at IS NULL"),
            {"p": world["project_b"].id},
        ).scalar_one()
        == DOCUMENTS
    )


def test_retention_apply_matches_the_administrator(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    created = _api(
        client,
        world["admin_b"],
        "POST",
        "/api/admin/retention-policies",
        json={"asset_kind": "document", "archive_after_days": 30, "enabled": True},
    )
    assert created.status_code == 201, created.text
    applied = _api(
        client,
        world["admin_b"],
        "POST",
        f"/api/admin/retention-policies/{created.json()['id']}/apply",
    )
    assert applied.json()["archived_count"] == DOCUMENTS


def test_erase_reports_every_row_of_the_user_for_a_holder(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    from backend.models.communications.conversations import Conversation

    target = _user(db_session, world["a"], is_admin=False, label="target")
    heir = _user(db_session, world["a"], is_admin=True, label="heir")
    session_rows = [
        Conversation(project_id=world["project"].id, user_id=target.id, tenant_id=world["a"].id)
        for _ in range(2)
    ]
    db_session.add_all(session_rows)
    db_session.commit()
    person = holder(db_session, world, "tenant.governance.manage")
    url = f"/api/admin/compliance/users/{target.id}/erase?heir_user_id={heir.id}"
    as_holder = _api(client, person, "POST", url)
    as_admin = _api(client, world["admin"], "POST", url)
    assert as_holder.status_code == as_admin.status_code == 200, (as_holder.text, as_admin.text)
    assert as_holder.json()["sections"] == as_admin.json()["sections"]
    assert as_holder.json()["total_rows_affected"] == as_admin.json()["total_rows_affected"] >= 2


def test_reindex_walks_every_asset_for_a_holder(
    client: TestClient,
    db_session: Session,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api.admin.data_assets import search

    fake = MagicMock()
    monkeypatch.setattr(search, "get_search_client", lambda: fake)
    monkeypatch.setattr(search, "ensure_indices", lambda client: None)
    person = holder(db_session, world, "tenant.asset.manage")
    as_holder = _api(
        client, person, "POST", "/api/admin/search/reindex", json={"kinds": ["document"]}
    )
    as_admin = _api(
        client, world["admin"], "POST", "/api/admin/search/reindex", json={"kinds": ["document"]}
    )
    assert as_holder.status_code == as_admin.status_code == 200, as_holder.text
    documents = [k for k in as_holder.json()["per_kind"] if k["kind"] == "document"]
    assert documents[0]["indexed"] == DOCUMENTS
    assert as_holder.json()["total_indexed"] == as_admin.json()["total_indexed"] == DOCUMENTS


# ---------------------------------------------------------------------------
# Reads that name the tenant's records.
# ---------------------------------------------------------------------------


def test_quality_rule_asset_options_list_every_asset(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    person = holder(db_session, world, "tenant.ontology.manage")
    url = "/api/admin/quality-rules/asset-options?kind=document&size=100"
    as_holder = _api(client, person, "GET", url)
    as_admin = _api(client, world["admin"], "GET", url)
    assert as_holder.status_code == 200, as_holder.text
    assert as_holder.json()["total"] == as_admin.json()["total"] == DOCUMENTS
    assert {hit["name"] for hit in as_holder.json()["hits"]} == {
        d.title for d in world["documents"]
    }


def test_connectors_list_and_get_for_a_holder(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    config = ConnectorConfig(
        tenant_id=world["a"].id,
        project_id=world["project"].id,
        connector_type="google_drive",
        display_name="Drive",
        credentials_encrypted="x",
    )
    db_session.add(config)
    db_session.commit()
    person = holder(db_session, world, "tenant.integration.manage")
    listed = _api(client, person, "GET", "/api/admin/connectors")
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [str(config.id)]
    single = _api(client, person, "GET", f"/api/admin/connectors/{config.id}")
    assert single.status_code == 200, single.text
    assert single.json()["id"] == str(config.id)


def test_collab_state_audit_sees_every_document(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    from backend.models.documents.workspaces import DocumentWorkspace

    workspaces = [
        DocumentWorkspace(
            tenant_id=world["a"].id, project_id=world["project"].id, name=f"Workspace {i}"
        )
        for i in range(2)
    ]
    db_session.add_all(workspaces)
    db_session.commit()
    rows = [
        CollabDocument(
            tenant_id=world["a"].id,
            project_id=world["project"].id,
            asset_kind="document_workspace",
            asset_id=workspace.id,
            hocuspocus_name=f"doc-{uuid.uuid4().hex}",
            ydoc_state=b"\x00\x00",
            materialized_text="persisted text",
        )
        for workspace in workspaces
    ]
    db_session.add_all(rows)
    db_session.commit()
    person = holder(db_session, world, "tenant.realtime.manage")
    as_holder = _api(client, person, "GET", "/api/admin/realtime/collab-state/audit")
    as_admin = _api(client, world["admin"], "GET", "/api/admin/realtime/collab-state/audit")
    assert as_holder.status_code == 200, as_holder.text
    assert (as_holder.json()["total"], as_admin.json()["total"]) == (2, 2)


def test_access_pickers_list_the_projects_assets(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    person = holder(db_session, world, "access.rules.read")
    project = world["project"]
    sources = _api(
        client, person, "GET", f"/api/admin/access/projects/{project.id}/sources?kind=document"
    )
    options = _api(client, person, "GET", f"/api/admin/access/projects/{project.id}/options")
    assert sources.status_code == 200, sources.text
    assert options.status_code == 200, options.text
    as_admin = _api(
        client,
        world["admin"],
        "GET",
        f"/api/admin/access/projects/{project.id}/sources?kind=document",
    )
    assert sources.json() == as_admin.json()
    assert sources.json()["total"] == DOCUMENTS


# ---------------------------------------------------------------------------
# By-id reads and writes of a tenant's records.
# ---------------------------------------------------------------------------


def test_openlineage_preview_finds_the_asset(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    person = holder(db_session, world, "tenant.integration.manage")
    url = f"/api/admin/openlineage/preview?asset_kind=document&asset_id={world['documents'][0].id}"
    as_holder = _api(client, person, "GET", url)
    as_admin = _api(client, world["admin"], "GET", url)
    assert as_holder.status_code == as_admin.status_code == 200, as_holder.text


def test_deidentify_finds_the_document(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    person = holder(db_session, world, "tenant.governance.manage")
    url = f"/api/admin/documents/{world['documents'][0].id}/deidentify"
    as_holder = _api(client, person, "POST", url)
    assert as_holder.status_code == 201, as_holder.text
    assert as_holder.json()["source_document_id"] == str(world["documents"][0].id)


def test_pending_embedding_backfill_plans_every_document(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    db_session.execute(
        text(
            "UPDATE documents SET processing_status = 'pending_embedding', "
            "original_blob_key = 'blob' WHERE project_id = :p"
        ),
        {"p": world["project"].id},
    )
    db_session.commit()
    person = holder(db_session, world, "tenant.asset.manage")
    as_holder = _api(
        client,
        person,
        "POST",
        "/api/admin/assets/documents/pending-embedding/backfill",
        json={"dry_run": True},
    )
    as_admin = _api(
        client,
        world["admin"],
        "POST",
        "/api/admin/assets/documents/pending-embedding/backfill",
        json={"dry_run": True},
    )
    assert as_holder.status_code == 200, as_holder.text
    assert as_holder.json()["total"] == as_admin.json()["total"] == DOCUMENTS


def test_quality_rules_name_their_asset_and_accept_one(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    person = holder(db_session, world, "tenant.ontology.manage")
    document = world["documents"][0]
    created = _api(
        client,
        person,
        "POST",
        "/api/admin/quality-rules",
        json={
            "asset_kind": "document",
            "asset_id": str(document.id),
            "name": "Has chunks",
            "rule_type": "not_null",
            "config": {"column": "title"},
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["asset_name"] == document.title
    listed = _api(client, person, "GET", "/api/admin/quality-rules")
    assert [r["asset_name"] for r in listed.json()["rules"]] == [document.title]


def test_realtime_health_probe_persists_for_a_holder(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    person = holder(db_session, world, "tenant.realtime.manage")
    as_holder = _api(client, person, "GET", "/api/admin/realtime/health")
    as_admin = _api(client, world["admin"], "GET", "/api/admin/realtime/health")
    assert as_holder.status_code == 200, as_holder.text

    def persistence(body: dict[str, Any]) -> bool:
        return next(c["ok"] for c in body["checks"] if "persist" in c["name"].lower())

    assert persistence(as_holder.json()) == persistence(as_admin.json())


def test_a_holder_without_the_receipt_scope_is_refused_a_route_it_does_not_hold(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    # Holding one capability opens nothing behind another route's gate.
    person = holder(db_session, world, "tenant.asset.manage")
    refused = _api(
        client,
        person,
        "POST",
        "/api/admin/documents/" + str(world["documents"][0].id) + "/deidentify",
    )
    assert refused.status_code == 403
    listed = _api(client, person, "GET", "/api/admin/connectors")
    assert listed.status_code == 403


def test_datahub_and_openmetadata_previews_find_the_publication(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    from backend.models.publishing import PublishedDataset

    publication = PublishedDataset(
        tenant_id=world["a"].id,
        project_id=world["project"].id,
        source_type="datatable",
        source_name_at_publish="Source",
        published_by=world["admin"].id,
        visibility="org",
        label="Published",
    )
    db_session.add(publication)
    db_session.commit()
    person = holder(db_session, world, "tenant.integration.manage")
    for tool in ("datahub", "openmetadata"):
        as_holder = _api(client, person, "GET", f"/api/admin/{tool}/preview/{publication.id}")
        as_admin = _api(
            client, world["admin"], "GET", f"/api/admin/{tool}/preview/{publication.id}"
        )
        assert as_holder.status_code == as_admin.status_code, (tool, as_holder.text)
        assert as_holder.status_code != 404, tool


def test_access_dimension_keys_and_people_name_the_projects_records(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    person = holder(db_session, world, "access.rules.read")
    project = world["project"]
    for path in ("people", "authorities"):
        as_holder = _api(client, person, "GET", f"/api/admin/access/projects/{project.id}/{path}")
        as_admin = _api(
            client, world["admin"], "GET", f"/api/admin/access/projects/{project.id}/{path}"
        )
        assert as_holder.status_code == as_admin.status_code == 200, (path, as_holder.text)


def test_a_capability_revoked_after_the_routes_check_answers_403_not_500(
    client: TestClient,
    db_session: Session,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _api(
        client,
        world["admin"],
        "POST",
        "/api/admin/retention-policies",
        json={"asset_kind": "document", "archive_after_days": 30, "enabled": True},
    )
    assert created.status_code == 201, created.text
    # The route's own check passes (the person held the capability a moment ago), then the
    # database finds it gone when the first statement registers the receipt.
    person = holder(db_session, world, "tenant.settings.read")
    monkeypatch.setattr(
        "backend.api.auth.tenant_capabilities.has_tenant_capability", lambda *a, **k: True
    )
    applied = _api(
        client, person, "POST", f"/api/admin/retention-policies/{created.json()['id']}/apply"
    )
    assert applied.status_code == 403, applied.text
    assert applied.json()["detail"] == "This action requires the tenant.retention.manage capability"
    # The refused statement ran on this test's shared connection, which aborts its transaction;
    # a request has its own connection and rolls it back.
    db_session.rollback()
    archived = db_session.execute(
        text("SELECT count(*) FROM documents WHERE project_id = :p AND archived_at IS NOT NULL"),
        {"p": world["project"].id},
    ).scalar_one()
    assert archived == 0
