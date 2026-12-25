"""Realtime collaboration API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.apps.realtime_collab_helpers import *  # noqa: F403


def test_document_workspace_is_derivative_of_source_document(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)

    res = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(doc.id)},
    )

    assert res.status_code == 201
    body = res.json()
    assert body["name"] == "Interview transcript"
    assert body["source_document_id"] == str(doc.id)
    assert body["materialized_text"] == "First paragraph.\n\nSecond paragraph."

    edge = db_session.scalars(select(AssetEdge)).one()
    assert edge.upstream_kind == AssetKind.DOCUMENT.value
    assert edge.upstream_id == doc.id
    assert edge.downstream_kind == AssetKind.DOCUMENT_WORKSPACE.value
    assert edge.downstream_id == uuid.UUID(body["id"])
    assert edge.edge_type == "edited_from"


def test_list_document_workspaces_filters_by_source_document(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    other_doc = _document(db_session, project)
    first = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(doc.id)},
    ).json()
    second = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(other_doc.id), "name": "Other draft"},
    ).json()

    res = admin_client.get(
        f"/api/projects/{project.id}/document-workspaces",
        params={"source_document_id": str(doc.id)},
    )

    assert res.status_code == 200, res.text
    rows = res.json()
    assert [row["id"] for row in rows] == [first["id"]]
    assert rows[0]["source_document_id"] == str(doc.id)
    assert rows[0]["id"] != second["id"]


def test_document_workspace_summary_omits_full_body(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    workspace = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(doc.id)},
    ).json()

    listed = admin_client.get(
        f"/api/projects/{project.id}/document-workspaces",
        params={"include_body": "false"},
    )
    summary = admin_client.get(f"/api/document-workspaces/{workspace['id']}/summary")

    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["materialized_text"] == ""
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["materialized_text_preview"] == "First paragraph.\n\nSecond paragraph."
    assert body["materialized_text_length"] == len("First paragraph.\n\nSecond paragraph.")


def test_list_document_workspaces_can_include_archived_source_match(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    workspace = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(doc.id)},
    ).json()
    archive_res = admin_client.post(
        f"/api/assets/{AssetKind.DOCUMENT_WORKSPACE.value}/{workspace['id']}/archive"
    )
    assert archive_res.status_code == 204

    active_res = admin_client.get(
        f"/api/projects/{project.id}/document-workspaces",
        params={"source_document_id": str(doc.id)},
    )
    archived_res = admin_client.get(
        f"/api/projects/{project.id}/document-workspaces",
        params={"source_document_id": str(doc.id), "include_archived": "true"},
    )

    assert active_res.status_code == 200, active_res.text
    assert active_res.json() == []
    assert archived_res.status_code == 200, archived_res.text
    rows = archived_res.json()
    assert [row["id"] for row in rows] == [workspace["id"]]
    assert rows[0]["archived_at"] is not None


def test_list_document_workspaces_rejects_cross_project_source_filter(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    other_project = Project(
        name="Other realtime project",
        description=None,
        owner_id=project.owner_id,
    )
    db_session.add(other_project)
    db_session.commit()
    db_session.refresh(other_project)
    other_doc = _document(db_session, other_project)

    res = admin_client.get(
        f"/api/projects/{project.id}/document-workspaces",
        params={"source_document_id": str(other_doc.id)},
    )

    assert res.status_code == 404, res.text
    assert res.json()["detail"] == "Source document not found"


def test_open_source_workspace_reuses_active_and_audits_decision(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    existing = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(doc.id)},
    ).json()

    res = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces/open-source/{doc.id}",
    )

    assert res.status_code == 200, res.text
    assert res.json()["id"] == existing["id"]
    audit = db_session.scalars(
        select(AuditLog)
        .where(AuditLog.event_type == "document_workspace.source_open")
        .where(AuditLog.target_id == existing["id"])
    ).one()
    assert audit.details["decision"] == "existing_active"
    assert audit.details["source_document_id"] == str(doc.id)


def test_open_source_workspace_restores_archived_and_audits_decision(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    existing = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(doc.id)},
    ).json()
    archive_res = admin_client.post(
        f"/api/assets/{AssetKind.DOCUMENT_WORKSPACE.value}/{existing['id']}/archive"
    )
    assert archive_res.status_code == 204

    res = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces/open-source/{doc.id}",
    )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["id"] == existing["id"]
    assert body["archived_at"] is None
    audit = db_session.scalars(
        select(AuditLog)
        .where(AuditLog.event_type == "document_workspace.source_open")
        .where(AuditLog.target_id == existing["id"])
    ).one()
    assert audit.details["decision"] == "restored_archived"
    restore_audit = db_session.scalars(
        select(AuditLog)
        .where(AuditLog.event_type == "asset.restore")
        .where(AuditLog.target_id == existing["id"])
    ).one()
    assert restore_audit.details["decision"] == "restored_by_source_open"


def test_open_source_workspace_creates_once_and_audits_decision(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)

    res = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces/open-source/{doc.id}",
    )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["source_document_id"] == str(doc.id)
    assert body["content_format"] == "docx"
    audit = db_session.scalars(
        select(AuditLog)
        .where(AuditLog.event_type == "document_workspace.source_open")
        .where(AuditLog.target_id == body["id"])
    ).one()
    assert audit.details["decision"] == "created"
