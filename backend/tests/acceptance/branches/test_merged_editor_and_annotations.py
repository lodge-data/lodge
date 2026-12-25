"""Content edited on a branch opens on Main as merged, and its annotations follow it.

On top of the season branch (``scenario.py``):

- **Editor.** Main has a spreadsheet open in the realtime editor (its Y.Doc is
  stored). The branch edits the spreadsheet (copy-on-write). After the merge,
  a new editor session on Main must start from the merged content, not replay
  Main's pre-branch Y.Doc, and the pre-merge session must be refused.
- **Avatars.** Main pictures the Box scores table; the branch re-pictures it
  and pictures the Scouting notes table it created. The branch's upload must
  not change the bytes Main serves before the merge, and after it Main serves
  what the branch served for both tables.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.tests.acceptance.branches import scenario as fixture_scenario
from backend.tests.integration.branches.branch_merge_helpers import commit_everything

PNG = b"\x89PNG\r\n\x1a\n"


def _sheet(value: str) -> dict[str, Any]:
    return {
        "sheetOrder": ["sheet1"],
        "sheets": {
            "sheet1": {"id": "sheet1", "name": "Sheet1", "cellData": {"0": {"0": {"v": value}}}}
        },
    }


def _cell(state: dict[str, Any]) -> str:
    return state["sheets"]["sheet1"]["cellData"]["0"]["0"]["v"]


def _open_editor(client: TestClient, workspace_id: str, headers: dict[str, str]) -> dict:
    response = client.post(
        "/api/realtime/sessions",
        headers=headers,
        json={
            "asset_kind": "spreadsheet_workspace",
            "asset_id": workspace_id,
            "doc_key": "workbook",
            "mode": "write",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _load(client: TestClient, session: dict) -> Any:
    return client.post(
        f"/api/internal/realtime/documents/{session['collab_document_id']}/load",
        json={"token": session["token"]},
    )


def _avatar(client: TestClient, kind: str, asset_id: Any, headers: dict[str, str]) -> Any:
    return client.get(f"/api/assets/{kind}/{asset_id}/avatar", headers=headers)


def _upload(
    client: TestClient, kind: str, asset_id: Any, body: bytes, headers: dict[str, str]
) -> None:
    response = client.post(
        f"/api/assets/{kind}/{asset_id}/avatar",
        headers=headers,
        files={"file": ("avatar.png", body, "image/png")},
    )
    assert response.status_code == 200, response.text


@pytest.fixture
def avatar_storage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    storage = TenantScopedBackend(
        LocalFilesystemBackend(tmp_path / "avatars", signing_secret="sacred-avatars")
    )
    for module in ("backend.modules.assets.avatars", "backend.api.assets.avatars"):
        monkeypatch.setattr(f"{module}.get_object_storage", lambda: storage)


def test_editor_state_and_avatars_after_the_merge(
    admin_client: TestClient,
    db_session: Session,
    branch_built: fixture_scenario.Scenario,
    avatar_storage: None,
    subtests: Any,
) -> None:
    scenario = branch_built
    project = str(scenario.project.id)
    branch_headers = scenario.headers

    # Main: a spreadsheet open in the editor, with its Y.Doc stored.
    created = admin_client.post(
        "/api/spreadsheet-workspaces", json={"project_id": project, "name": "Depth chart"}
    )
    assert created.status_code in (200, 201), created.text
    sheet_id = created.json()["id"]
    main_edit = admin_client.patch(
        f"/api/spreadsheet-workspaces/{sheet_id}", json={"state_json": _sheet("Main draft")}
    )
    assert main_edit.status_code == 200, main_edit.text
    main_editor = _open_editor(admin_client, sheet_id, {})
    stored = admin_client.post(
        f"/api/internal/realtime/documents/{main_editor['collab_document_id']}/store",
        json={
            "token": main_editor["token"],
            "ydoc_state_hex": "00aa",
            "materialized_json": _sheet("Main draft"),
        },
    )
    assert stored.status_code == 200, stored.text
    # Main: a picture of the Box scores table.
    box = scenario.box_table_id
    _upload(admin_client, "datatable", box, PNG + b"main", {})

    # The branch edits the spreadsheet and re-pictures both tables.
    branch_edit = admin_client.patch(
        f"/api/spreadsheet-workspaces/{sheet_id}",
        headers=branch_headers,
        json={"state_json": _sheet("Branch final")},
    )
    assert branch_edit.status_code == 200, branch_edit.text
    _upload(admin_client, "datatable", box, PNG + b"branch", branch_headers)
    _upload(admin_client, "datatable", scenario.scouting_table_id, PNG + b"scout", branch_headers)
    db_session.expire_all()
    commit_everything(db_session, scenario.branch)

    with subtests.test(msg="a branch upload leaves Main's picture alone"):
        assert _avatar(admin_client, "datatable", box, {}).content == PNG + b"main"
        assert _avatar(admin_client, "datatable", box, branch_headers).content == PNG + b"branch"

    fixture_scenario.merge(admin_client, db_session, scenario)

    with subtests.test(msg="a new editor session on Main opens the merged content"):
        reopened = _open_editor(admin_client, sheet_id, {})
        loaded = _load(admin_client, reopened)
        assert loaded.status_code == 200, loaded.text
        assert loaded.json()["ydoc_state"] is None
        assert _cell(loaded.json()["materialized_json"]) == "Branch final"
        detail = admin_client.get(f"/api/spreadsheet-workspaces/{sheet_id}")
        assert _cell(detail.json()["state_json"]) == "Branch final"
    with subtests.test(msg="the editor session opened before the merge is refused"):
        stale = admin_client.post(
            f"/api/internal/realtime/documents/{main_editor['collab_document_id']}/store",
            json={
                "token": main_editor["token"],
                "ydoc_state_hex": "00bb",
                "materialized_json": _sheet("Main draft"),
            },
        )
        assert stale.status_code == 409, stale.text
    with subtests.test(msg="Main serves the pictures the branch served"):
        assert _avatar(admin_client, "datatable", box, {}).content == PNG + b"branch"
        scouting = _avatar(admin_client, "datatable", scenario.scouting_table_id, {})
        assert scouting.status_code == 200 and scouting.content == PNG + b"scout"
