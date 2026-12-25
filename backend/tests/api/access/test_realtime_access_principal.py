"""Collaboration callbacks restore their user and reject a disabled token owner."""

import pytest

from backend.tests.api.apps.realtime_collab_helpers import _document


@pytest.mark.parametrize("action", ["load", "store", "audit", "authenticate"])
def test_callback_rechecks_the_active_owner(admin_client, db_session, admin_user, project, action):
    document = _document(db_session, project)
    workspace = admin_client.post(
        f"/api/projects/{project.id}/document-workspaces",
        json={"source_document_id": str(document.id)},
    )
    assert workspace.status_code == 201, workspace.text
    issued = admin_client.post(
        "/api/realtime/sessions",
        json={
            "asset_kind": "document_workspace",
            "asset_id": workspace.json()["id"],
            "doc_key": "body",
            "mode": "write",
        },
    )
    assert issued.status_code == 200, issued.text
    body = issued.json()
    url = (
        "/api/internal/realtime/authenticate"
        if action == "authenticate"
        else f"/api/internal/realtime/documents/{body['collab_document_id']}/{action}"
    )
    payload = {"token": body["token"]}
    if action == "store":
        payload.update(ydoc_state_hex="00ff", materialized_text="Callback edit")
    elif action == "audit":
        payload.update(verb="realtime.connection.join", socket_id="principal-probe")
    admin_client.cookies.clear()
    accepted = admin_client.post(url, json=payload)
    assert accepted.status_code == 200, accepted.text
    admin_user.is_active = False
    db_session.add(admin_user)
    db_session.commit()
    refused = admin_client.post(url, json=payload)
    assert refused.status_code == 401, refused.text
