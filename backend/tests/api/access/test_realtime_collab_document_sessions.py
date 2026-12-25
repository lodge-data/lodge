"""Realtime collaboration API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.config import settings
from backend.tests.api.apps.realtime_collab_helpers import *  # noqa: F403


def test_realtime_session_creates_scoped_collab_document(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    workspace_id = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(doc.id)},
    ).json()["id"]

    res = admin_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "document_workspace",
            "asset_id": workspace_id,
            "doc_key": "body",
            "mode": "write",
        },
    )

    assert res.status_code == 200
    body = res.json()
    ws_url = urlsplit(body["ws_url"])
    assert ws_url.scheme == "ws"
    assert ws_url.hostname in {"localhost", "127.0.0.1"}
    assert ws_url.port == 1234
    assert body["mode"] == "write"
    assert body["hocuspocus_name"].endswith(f":document_workspace:{workspace_id}:body")

    collab = db_session.scalars(select(CollabDocument)).one()
    assert collab.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value
    assert collab.asset_id == uuid.UUID(workspace_id)
    assert collab.doc_key == "body"
    assert collab.materialized_text == "First paragraph.\n\nSecond paragraph."

    auth = admin_client.post(
        "/api/internal/realtime/authenticate",
        json={"token": body["token"]},
    )
    assert auth.status_code == 200
    assert auth.json()["collab_document_id"] == body["collab_document_id"]

    load = admin_client.post(
        f"/api/internal/realtime/documents/{body['collab_document_id']}/load",
        json={"token": body["token"]},
    )
    assert load.status_code == 200
    assert load.json()["materialized_text"] == "First paragraph.\n\nSecond paragraph."

    store = admin_client.post(
        f"/api/internal/realtime/documents/{body['collab_document_id']}/store",
        json={
            "token": body["token"],
            "ydoc_state_hex": "00ff",
            "materialized_text": "Edited collaboratively.",
            "materialized_json": {"type": "doc", "content": []},
        },
    )
    assert store.status_code == 200

    db_session.refresh(collab)
    assert collab.ydoc_state == b"\x00\xff"
    assert collab.materialized_text == "Edited collaboratively."


def test_realtime_session_same_origin_tracks_trusted_public_host(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "realtime_hocuspocus_ws_url", "same-origin")
    monkeypatch.setattr(settings, "trust_proxy_headers", True)
    doc = _document(db_session, project)
    workspace_id = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(doc.id)},
    ).json()["id"]

    response = admin_client.post(
        "/api/realtime/sessions",
        headers={
            "x-forwarded-host": "schools.example.edu",
            "x-forwarded-proto": "https",
        },
        json={
            "asset_kind": "document_workspace",
            "asset_id": workspace_id,
            "doc_key": "body",
            "mode": "write",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["ws_url"] == "wss://schools.example.edu/realtime-collab"


def test_realtime_internal_audit_records_join_disconnect_and_write_failure(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    workspace_id = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(doc.id)},
    ).json()["id"]
    session_res = admin_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "document_workspace",
            "asset_id": workspace_id,
            "doc_key": "body",
            "mode": "write",
        },
    )
    collab_id = session_res.json()["collab_document_id"]
    token = session_res.json()["token"]

    for body in [
        {
            "token": token,
            "verb": "realtime.connection.join",
            "socket_id": "socket-1",
            "clients_count": 1,
        },
        {
            "token": token,
            "verb": "realtime.connection.disconnect",
            "socket_id": "socket-1",
            "clients_count": 0,
        },
        {
            "token": token,
            "verb": "realtime.document.store_failed",
            "error_message": "database unavailable",
        },
    ]:
        res = admin_client.post(
            f"/api/internal/realtime/documents/{collab_id}/audit",
            json=body,
        )
        assert res.status_code == 200, res.text

    events = db_session.scalars(
        select(DomainEvent)
        .where(DomainEvent.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value)
        .where(DomainEvent.asset_id == uuid.UUID(workspace_id))
        .where(
            DomainEvent.verb.in_(
                [
                    "realtime.connection.join",
                    "realtime.connection.disconnect",
                    "realtime.document.store_failed",
                ]
            )
        )
        .order_by(DomainEvent.emitted_at)
    ).all()
    assert [event.verb for event in events] == [
        "realtime.connection.join",
        "realtime.connection.disconnect",
        "realtime.document.store_failed",
    ]
    assert events[0].payload["socket_id"] == "socket-1"
    assert events[1].payload["clients_count"] == 0
    assert events[2].payload["error_message"] == "database unavailable"
    connection = db_session.scalars(
        select(RealtimeConnection).where(RealtimeConnection.socket_id == "socket-1")
    ).one()
    assert connection.project_id == project.id
    assert connection.collab_document_id == uuid.UUID(collab_id)
    assert connection.disconnected_at is not None
    assert connection.disconnect_reason == "disconnect"


def test_realtime_checkpoint_versions_collab_document(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    workspace_id = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(doc.id)},
    ).json()["id"]
    session_res = admin_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "document_workspace",
            "asset_id": workspace_id,
            "doc_key": "body",
            "mode": "write",
        },
    )
    collab_id = session_res.json()["collab_document_id"]
    token = session_res.json()["token"]

    store = admin_client.post(
        f"/api/internal/realtime/documents/{collab_id}/store",
        json={
            "token": token,
            "ydoc_state_hex": "00ff",
            "materialized_text": "Edited collaboratively.",
            "materialized_json": {"type": "doc", "content": []},
        },
    )
    assert store.status_code == 200

    res = admin_client.post(f"/api/realtime/documents/{collab_id}/checkpoint?label=manual")

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["asset_kind"] == AssetKind.DOCUMENT_WORKSPACE.value
    assert body["asset_id"] == workspace_id
    assert body["label"] == "manual"
    assert body["version_number"] == 2
    assert body["snapshot"]["document_workspace_id"] == workspace_id
    assert body["snapshot"]["materialized_text"] == "Edited collaboratively."
    assert body["snapshot"]["materialized_json"] == {"type": "doc", "content": []}
    assert body["snapshot"]["realtime_collab"]["doc_key"] == "body"
    assert body["snapshot"]["realtime_collab"]["ydoc_state_hex"] == "00ff"

    collab = db_session.get(CollabDocument, uuid.UUID(collab_id))
    assert collab is not None
    db_session.refresh(collab)
    assert collab.last_checkpoint_version_id == uuid.UUID(body["id"])


def test_realtime_checkpoint_applies_client_materialization_before_versioning(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)
    workspace_id = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(doc.id)},
    ).json()["id"]
    session_res = admin_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "document_workspace",
            "asset_id": workspace_id,
            "doc_key": "body",
            "mode": "write",
        },
    )
    collab_id = session_res.json()["collab_document_id"]

    res = admin_client.post(
        f"/api/realtime/documents/{collab_id}/checkpoint?label=visible-editor-state",
        json={
            "materialized_text": "Draft currently visible in the editor.",
            "materialized_json": {"type": "doc", "content": [{"type": "paragraph"}]},
        },
    )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["snapshot"]["materialized_text"] == "Draft currently visible in the editor."
    assert body["snapshot"]["materialized_json"] == {
        "type": "doc",
        "content": [{"type": "paragraph"}],
    }
    assert body["snapshot"]["realtime_collab"]["materialized_text"] == (
        "Draft currently visible in the editor."
    )

    workspace = db_session.get(DocumentWorkspace, uuid.UUID(workspace_id))
    collab = db_session.get(CollabDocument, uuid.UUID(collab_id))
    assert workspace is not None
    assert collab is not None
    db_session.refresh(workspace)
    db_session.refresh(collab)
    assert workspace.materialized_text == "Draft currently visible in the editor."
    # Renamed in migration 0187. The realtime checkpoint path writes
    # into the renamed column even though no new realtime sessions are
    # minted for document workspaces post-cutover.
    assert workspace.legacy_blocknote_json == {
        "type": "doc",
        "content": [{"type": "paragraph"}],
    }
    assert collab.materialized_text == "Draft currently visible in the editor."
    assert collab.last_checkpoint_version_id == uuid.UUID(body["id"])
