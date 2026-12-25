"""Realtime collaboration API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.apps.realtime_collab_helpers import *  # noqa: F403


def test_realtime_session_stores_transform_source_code(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    transform = admin_client.post(
        "/api/transforms",
        json={
            "project_id": str(project.id),
            "display_name": "Realtime SQL",
            "kind": "sql",
            "source_code": "select 1 as value",
            "inputs": [],
        },
    ).json()

    session_res = admin_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "transform",
            "asset_id": transform["id"],
            "doc_key": "source_code",
            "mode": "write",
        },
    )

    assert session_res.status_code == 200, session_res.text
    collab_id = session_res.json()["collab_document_id"]
    load = admin_client.post(
        f"/api/internal/realtime/documents/{collab_id}/load",
        json={"token": session_res.json()["token"]},
    )
    assert load.status_code == 200
    assert load.json()["materialized_text"] == "select 1 as value"
    assert load.json()["materialized_json"]["source_code"] == "select 1 as value"

    store = admin_client.post(
        f"/api/internal/realtime/documents/{collab_id}/store",
        json={
            "token": session_res.json()["token"],
            "ydoc_state_hex": "00bb",
            "materialized_text": "select 2 as value",
        },
    )

    assert store.status_code == 200, store.text
    row = db_session.get(Transform, uuid.UUID(transform["id"]))
    assert row is not None
    db_session.refresh(row)
    assert row.source_code == "select 2 as value"
    assert row.version == 2


def test_realtime_checkpoint_versions_transform_source_code(
    admin_client: TestClient,
    project: Project,
) -> None:
    transform = admin_client.post(
        "/api/transforms",
        json={
            "project_id": str(project.id),
            "display_name": "Checkpointed SQL",
            "kind": "sql",
            "source_code": "select 1 as value",
            "inputs": [],
        },
    ).json()
    session_res = admin_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "transform",
            "asset_id": transform["id"],
            "doc_key": "source_code",
            "mode": "write",
        },
    )
    collab_id = session_res.json()["collab_document_id"]

    store = admin_client.post(
        f"/api/internal/realtime/documents/{collab_id}/store",
        json={
            "token": session_res.json()["token"],
            "ydoc_state_hex": "00cc",
            "materialized_text": "select 3 as value",
        },
    )
    assert store.status_code == 200, store.text

    res = admin_client.post(f"/api/realtime/documents/{collab_id}/checkpoint?label=live-sql")

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["asset_kind"] == AssetKind.TRANSFORM.value
    assert body["asset_id"] == transform["id"]
    assert body["label"] == "live-sql"
    assert body["version_number"] == 2
    assert body["snapshot"]["display_name"] == "Checkpointed SQL"
    assert body["snapshot"]["source_code"] == "select 3 as value"
    assert body["snapshot"]["realtime_collab"]["doc_key"] == "source_code"
    assert body["snapshot"]["realtime_collab"]["ydoc_state_hex"] == "00cc"


def test_realtime_session_stores_spreadsheet_workbook_state(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workbook = {
        "id": "workbook-1",
        "sheetOrder": ["sheet1"],
        "sheets": {
            "sheet1": {
                "id": "sheet1",
                "name": "Sheet1",
                "rowCount": 2,
                "columnCount": 2,
                "cellData": {"0": {"0": {"v": "old"}}},
            }
        },
    }
    workspace = SpreadsheetWorkspace(
        project_id=project.id,
        name="Realtime Sheet",
        state_json=workbook,
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)

    session_res = admin_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "spreadsheet_workspace",
            "asset_id": str(workspace.id),
            "doc_key": "workbook",
            "mode": "write",
        },
    )

    assert session_res.status_code == 200, session_res.text
    collab_id = session_res.json()["collab_document_id"]
    load = admin_client.post(
        f"/api/internal/realtime/documents/{collab_id}/load",
        json={"token": session_res.json()["token"]},
    )
    assert load.status_code == 200
    assert load.json()["materialized_json"]["sheets"]["sheet1"]["cellData"]["0"]["0"] == {
        "v": "old"
    }

    edited = {
        **workbook,
        "sheets": {
            "sheet1": {
                **workbook["sheets"]["sheet1"],
                "cellData": {"0": {"0": {"v": "new"}, "1": {"v": 42}}},
            }
        },
    }
    store = admin_client.post(
        f"/api/internal/realtime/documents/{collab_id}/store",
        json={
            "token": session_res.json()["token"],
            "ydoc_state_hex": "00dd",
            "materialized_json": edited,
        },
    )

    assert store.status_code == 200, store.text
    db_session.refresh(workspace)
    assert workspace.state_json["sheets"]["sheet1"]["cellData"]["0"]["0"]["v"] == "new"
    assert workspace.state_json["sheets"]["sheet1"]["cellData"]["0"]["1"]["v"] == 42


def test_realtime_checkpoint_versions_spreadsheet_workbook_state(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = SpreadsheetWorkspace(
        project_id=project.id,
        name="Checkpointed Sheet",
        state_json={
            "sheetOrder": ["sheet1"],
            "sheets": {
                "sheet1": {
                    "id": "sheet1",
                    "name": "Sheet1",
                    "cellData": {"0": {"0": {"v": "before"}}},
                }
            },
        },
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    session_res = admin_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "spreadsheet_workspace",
            "asset_id": str(workspace.id),
            "doc_key": "workbook",
            "mode": "write",
        },
    )
    collab_id = session_res.json()["collab_document_id"]

    res = admin_client.post(
        f"/api/realtime/documents/{collab_id}/checkpoint?label=live-workbook",
        json={
            "materialized_json": {
                "sheetOrder": ["sheet1"],
                "sheets": {
                    "sheet1": {
                        "id": "sheet1",
                        "name": "Sheet1",
                        "cellData": {"0": {"0": {"v": "during-checkpoint"}}},
                    }
                },
            },
        },
    )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["asset_kind"] == AssetKind.SPREADSHEET_WORKSPACE.value
    assert body["asset_id"] == str(workspace.id)
    assert body["label"] == "live-workbook"
    assert body["snapshot"]["workspace_id"] == str(workspace.id)
    assert body["snapshot"]["state_json"]["sheets"]["sheet1"]["cellData"]["0"]["0"]["v"] == (
        "during-checkpoint"
    )
    assert body["snapshot"]["realtime_collab"]["doc_key"] == "workbook"


def test_realtime_session_denies_cross_project_asset_access(
    user_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)

    res = user_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "document",
            "asset_id": str(doc.id),
            "doc_key": "body",
            "mode": "read",
        },
    )

    assert res.status_code == 404


def test_realtime_checkpoint_denies_cross_project_asset_access(
    user_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    workspace = DocumentWorkspace(
        project_id=project.id,
        name="Admin-only workspace",
        source_document_id=doc.id,
        materialized_text="First paragraph.\n\nSecond paragraph.",
    )
    db_session.add(workspace)
    db_session.flush()
    collab = CollabDocument(
        project_id=project.id,
        asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
        asset_id=workspace.id,
        doc_key="body",
        hocuspocus_name=f"{project.id}:document_workspace:{workspace.id}:body",
    )
    db_session.add(collab)
    db_session.commit()
    db_session.refresh(collab)

    res = user_client.post(f"/api/realtime/documents/{collab.id}/checkpoint")

    assert res.status_code == 404


def test_realtime_session_rejects_source_document_body_write(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)

    res = admin_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "document",
            "asset_id": str(doc.id),
            "doc_key": "body",
            "mode": "write",
        },
    )

    assert res.status_code == 400


def test_realtime_write_session_rejects_lapsed_irb_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    workspace = DocumentWorkspace(
        project_id=project.id,
        name="Lapsed IRB workspace",
        source_document_id=doc.id,
        materialized_text="Controlled draft.",
    )
    db_session.add(workspace)
    db_session.flush()
    project.irb_metadata = _irb_metadata(
        date.today() - timedelta(days=30),
        date.today() - timedelta(days=1),
    )
    db_session.add(project)
    db_session.commit()
    db_session.refresh(workspace)

    res = admin_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "document_workspace",
            "asset_id": str(workspace.id),
            "doc_key": "body",
            "mode": "write",
        },
    )

    assert res.status_code == 403
    assert "expired" in res.text.lower()


def test_realtime_checkpoint_rejects_lapsed_irb_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    workspace = DocumentWorkspace(
        project_id=project.id,
        name="Lapsed IRB checkpoint",
        source_document_id=doc.id,
        materialized_text="Controlled draft.",
    )
    db_session.add(workspace)
    db_session.flush()
    collab = CollabDocument(
        project_id=project.id,
        asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
        asset_id=workspace.id,
        doc_key="body",
        hocuspocus_name=f"{project.id}:document_workspace:{workspace.id}:body",
    )
    db_session.add(collab)
    project.irb_metadata = _irb_metadata(
        date.today() - timedelta(days=30),
        date.today() - timedelta(days=1),
    )
    db_session.add(project)
    db_session.commit()
    db_session.refresh(collab)

    res = admin_client.post(
        f"/api/realtime/documents/{collab.id}/checkpoint",
        json={"materialized_text": "Blocked update"},
    )

    assert res.status_code == 403
    assert "expired" in res.text.lower()
