"""Tests for ``/research/conversations/{cid}/tabs`` CRUD.

The tab table backs cross-tab agent context: the agent reads open tabs in
addition to the active one. These tests cover the HTTP-level invariants:

- ownership and project-access gates
- idempotent reopen on ``(workspace_kind, workspace_id)``
- ``position`` stays contiguous through opens/closes/reorders
- active-pointer fallback when the active tab closes
- the partial unique index is never violated mid-transaction
  (verified indirectly: a passing close-then-reopen sequence proves
  the bump-then-pack repack works under the index)
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.communications.conversations import (
    Conversation,
    ConversationWorkspaceTab,
)
from backend.models.projects.projects import Project
from backend.models.transforms import Transform

pytestmark = pytest.mark.integration


def _seed_conversation(
    session: Session, project: Project, user: User, *, mode: str = "research"
) -> Conversation:
    conv = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=user.id,
        title="Tabs test",
        mode=mode,
    )
    session.add(conv)
    session.commit()
    session.refresh(conv)
    return conv


def _seed_transform(session: Session, project: Project, name: str = "ws") -> Transform:
    ws = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=name,
        kind="sql",
        source_code="select 1",
        inputs=[],
    )
    session.add(ws)
    session.commit()
    session.refresh(ws)
    return ws


def _seed_missing_spreadsheet_tab(
    session: Session, conv: Conversation
) -> ConversationWorkspaceTab:
    tab = ConversationWorkspaceTab(
        conversation_id=conv.id,
        workspace_kind="spreadsheet",
        workspace_id=uuid.uuid4(),
        position=0,
    )
    session.add(tab)
    session.flush()
    conv.active_tab_id = tab.id
    session.add(conv)
    session.commit()
    return tab


def _open_tab(
    client: TestClient,
    conv: Conversation,
    workspace_id: uuid.UUID,
    *,
    set_active: bool = True,
    position: int | None = None,
):
    body: dict = {
        "workspace_kind": "transform",
        "workspace_id": str(workspace_id),
        "set_active": set_active,
    }
    if position is not None:
        body["position"] = position
    return client.post(f"/api/research/conversations/{conv.id}/tabs", json=body)


class TestListTabs:
    def test_returns_empty_state_for_new_conversation(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)

        response = admin_client.get(f"/api/research/conversations/{conv.id}/tabs")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body == {"tabs": [], "active_tab_id": None}

    def test_unknown_conversation_404(
        self,
        admin_client: TestClient,
    ):
        response = admin_client.get(f"/api/research/conversations/{uuid.uuid4()}/tabs")
        assert response.status_code == 404


class TestOpenTab:
    def test_open_first_tab_sets_active_and_position_zero(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws = _seed_transform(db_session, project)

        response = _open_tab(admin_client, conv, ws.id)

        assert response.status_code == 201, response.text
        body = response.json()
        assert len(body["tabs"]) == 1
        tab = body["tabs"][0]
        assert tab["position"] == 0
        assert tab["workspace_kind"] == "transform"
        assert tab["workspace_id"] == str(ws.id)
        assert tab["is_active"] is True
        assert body["active_tab_id"] == tab["id"]

    def test_idempotent_reopen_returns_existing_row(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws = _seed_transform(db_session, project)

        first = _open_tab(admin_client, conv, ws.id)
        first_tab_id = first.json()["tabs"][0]["id"]

        second = _open_tab(admin_client, conv, ws.id)

        assert second.status_code == 201
        body = second.json()
        assert len(body["tabs"]) == 1
        assert body["tabs"][0]["id"] == first_tab_id

        rows = list(
            db_session.exec(
                select(ConversationWorkspaceTab).where(
                    ConversationWorkspaceTab.conversation_id == conv.id,
                    ConversationWorkspaceTab.closed_at.is_(None),  # type: ignore[union-attr]
                )
            ).all()
        )
        assert len(rows) == 1

    def test_open_multiple_tabs_get_sequential_positions(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws_a = _seed_transform(db_session, project, "a")
        ws_b = _seed_transform(db_session, project, "b")
        ws_c = _seed_transform(db_session, project, "c")

        _open_tab(admin_client, conv, ws_a.id)
        _open_tab(admin_client, conv, ws_b.id)
        response = _open_tab(admin_client, conv, ws_c.id)

        assert response.status_code == 201
        positions = [t["position"] for t in response.json()["tabs"]]
        assert positions == [0, 1, 2]

    def test_open_at_position_shifts_existing_tabs(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws_a = _seed_transform(db_session, project, "a")
        ws_b = _seed_transform(db_session, project, "b")
        ws_c = _seed_transform(db_session, project, "c")

        _open_tab(admin_client, conv, ws_a.id)
        _open_tab(admin_client, conv, ws_b.id)
        response = _open_tab(admin_client, conv, ws_c.id, position=1)

        assert response.status_code == 201
        tabs = response.json()["tabs"]
        ordered_ws = [t["workspace_id"] for t in tabs]
        assert ordered_ws == [str(ws_a.id), str(ws_c.id), str(ws_b.id)]
        assert [t["position"] for t in tabs] == [0, 1, 2]

    def test_set_active_false_keeps_previous_active(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws_a = _seed_transform(db_session, project, "a")
        ws_b = _seed_transform(db_session, project, "b")

        first = _open_tab(admin_client, conv, ws_a.id)
        active_before = first.json()["active_tab_id"]

        second = _open_tab(admin_client, conv, ws_b.id, set_active=False)

        assert second.status_code == 201
        assert second.json()["active_tab_id"] == active_before

    def test_open_unknown_workspace_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)

        response = admin_client.post(
            f"/api/research/conversations/{conv.id}/tabs",
            json={
                "workspace_kind": "transform",
                "workspace_id": str(uuid.uuid4()),
            },
        )
        assert response.status_code == 404


class TestCloseTab:
    def test_close_tab_repacks_positions(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws_a = _seed_transform(db_session, project, "a")
        ws_b = _seed_transform(db_session, project, "b")
        ws_c = _seed_transform(db_session, project, "c")

        _open_tab(admin_client, conv, ws_a.id)
        b_resp = _open_tab(admin_client, conv, ws_b.id)
        b_id = next(t["id"] for t in b_resp.json()["tabs"] if t["workspace_id"] == str(ws_b.id))
        _open_tab(admin_client, conv, ws_c.id)

        response = admin_client.delete(f"/api/research/conversations/{conv.id}/tabs/{b_id}")

        assert response.status_code == 200, response.text
        tabs = response.json()["tabs"]
        ws_ids = [t["workspace_id"] for t in tabs]
        assert ws_ids == [str(ws_a.id), str(ws_c.id)]
        assert [t["position"] for t in tabs] == [0, 1]

    def test_closing_active_tab_falls_back_to_next_slot(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws_a = _seed_transform(db_session, project, "a")
        ws_b = _seed_transform(db_session, project, "b")
        ws_c = _seed_transform(db_session, project, "c")

        _open_tab(admin_client, conv, ws_a.id, set_active=True)
        b_resp = _open_tab(admin_client, conv, ws_b.id, set_active=True)
        b_id = next(t["id"] for t in b_resp.json()["tabs"] if t["workspace_id"] == str(ws_b.id))
        _open_tab(admin_client, conv, ws_c.id, set_active=False)

        response = admin_client.delete(f"/api/research/conversations/{conv.id}/tabs/{b_id}")

        body = response.json()
        active_id = body["active_tab_id"]
        active_tab = next(t for t in body["tabs"] if t["id"] == active_id)
        assert active_tab["workspace_id"] == str(ws_c.id)

    @pytest.mark.parametrize("unavailable", [False, True])
    def test_closing_last_tab_clears_active(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        unavailable: bool,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        if unavailable:
            tab_id = _seed_missing_spreadsheet_tab(db_session, conv).id
            listed = admin_client.get(f"/api/research/conversations/{conv.id}/tabs")
            assert listed.json() == {"tabs": [], "active_tab_id": None}
            seeded = admin_client.get(f"/api/research/conversations/{conv.id}/seed")
            assert seeded.json() == {"tabs": [], "active_tab_id": None, "seed": None}
        else:
            ws = _seed_transform(db_session, project)
            opened = _open_tab(admin_client, conv, ws.id)
            tab_id = opened.json()["tabs"][0]["id"]

        response = admin_client.delete(f"/api/research/conversations/{conv.id}/tabs/{tab_id}")

        assert response.status_code == 200, response.text
        assert response.json() == {"tabs": [], "active_tab_id": None}

    def test_close_then_reopen_same_workspace_creates_fresh_row(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws = _seed_transform(db_session, project)
        first = _open_tab(admin_client, conv, ws.id).json()["tabs"][0]
        admin_client.delete(f"/api/research/conversations/{conv.id}/tabs/{first['id']}")

        second = _open_tab(admin_client, conv, ws.id)
        assert second.status_code == 201
        new_tabs = second.json()["tabs"]
        assert len(new_tabs) == 1
        assert new_tabs[0]["id"] != first["id"]
        assert new_tabs[0]["workspace_id"] == str(ws.id)

    def test_close_unknown_tab_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        response = admin_client.delete(f"/api/research/conversations/{conv.id}/tabs/{uuid.uuid4()}")
        assert response.status_code == 404


class TestSetActive:
    def test_switch_active_tab(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws_a = _seed_transform(db_session, project, "a")
        ws_b = _seed_transform(db_session, project, "b")
        a_resp = _open_tab(admin_client, conv, ws_a.id, set_active=True)
        a_id = a_resp.json()["tabs"][0]["id"]
        _open_tab(admin_client, conv, ws_b.id, set_active=True)

        response = admin_client.patch(
            f"/api/research/conversations/{conv.id}/tabs/active",
            json={"tab_id": a_id},
        )

        assert response.status_code == 200, response.text
        assert response.json()["active_tab_id"] == a_id

    def test_activate_unknown_tab_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        response = admin_client.patch(
            f"/api/research/conversations/{conv.id}/tabs/active",
            json={"tab_id": str(uuid.uuid4())},
        )
        assert response.status_code == 404


class TestReorderTabs:
    def test_full_list_reorder(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws_a = _seed_transform(db_session, project, "a")
        ws_b = _seed_transform(db_session, project, "b")
        ws_c = _seed_transform(db_session, project, "c")
        a = _open_tab(admin_client, conv, ws_a.id).json()["tabs"][0]["id"]
        b = _open_tab(admin_client, conv, ws_b.id).json()["tabs"][1]["id"]
        c = _open_tab(admin_client, conv, ws_c.id).json()["tabs"][2]["id"]

        response = admin_client.patch(
            f"/api/research/conversations/{conv.id}/tabs/order",
            json={"ordered_tab_ids": [c, a, b]},
        )

        assert response.status_code == 200, response.text
        new_tabs = response.json()["tabs"]
        assert [t["id"] for t in new_tabs] == [c, a, b]
        assert [t["position"] for t in new_tabs] == [0, 1, 2]

    def test_reorder_reconciles_concurrent_open_and_close(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws_a = _seed_transform(db_session, project, "a")
        ws_b = _seed_transform(db_session, project, "b")
        ws_c = _seed_transform(db_session, project, "c")
        a = _open_tab(admin_client, conv, ws_a.id).json()["tabs"][0]["id"]
        b = _open_tab(admin_client, conv, ws_b.id).json()["tabs"][1]["id"]
        c = _open_tab(admin_client, conv, ws_c.id).json()["tabs"][2]["id"]

        response = admin_client.patch(
            f"/api/research/conversations/{conv.id}/tabs/order",
            json={"ordered_tab_ids": [c, str(uuid.uuid4()), a]},
        )

        assert response.status_code == 200, response.text
        assert [tab["id"] for tab in response.json()["tabs"]] == [c, b, a]


class TestOwnership:
    def test_other_users_conversation_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ):
        conv = _seed_conversation(db_session, project, normal_user)

        tab = _seed_missing_spreadsheet_tab(db_session, conv)

        path = f"/api/research/conversations/{conv.id}/tabs"
        assert admin_client.get(path).status_code == 404
        assert admin_client.delete(f"{path}/{tab.id}").status_code == 404
        db_session.refresh(tab)
        assert tab.closed_at is None


class TestWorkspaceNames:
    """Tabs carry the target workspace's own name.

    The tab row stores only ``(workspace_kind, workspace_id)``; the name
    is resolved live from the workspace row through the registry's
    ``model_loader``/``name_column``, so a rename shows up on the next
    tab round-trip and no per-kind branch is needed.
    """

    def test_open_and_list_return_the_workspace_name(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws = _seed_transform(db_session, project, "Quarterly revenue")

        opened = _open_tab(admin_client, conv, ws.id).json()
        assert opened["tabs"][0]["workspace_name"] == "Quarterly revenue"

        listed = admin_client.get(f"/api/research/conversations/{conv.id}/tabs").json()
        assert listed["tabs"][0]["workspace_name"] == "Quarterly revenue"

    def test_rename_is_reflected_on_the_next_read(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = _seed_conversation(db_session, project, admin_user)
        ws = _seed_transform(db_session, project, "Before")
        _open_tab(admin_client, conv, ws.id)

        ws.display_name = "After"
        db_session.add(ws)
        db_session.commit()

        listed = admin_client.get(f"/api/research/conversations/{conv.id}/tabs").json()
        assert listed["tabs"][0]["workspace_name"] == "After"

    def test_seed_payload_carries_names_too(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        # The frontend hydrates tabs from ``/seed`` on conversation load
        # and from ``/tabs`` on every mutation; a name missing from
        # either path makes tabs flip between name and kind label.
        conv = _seed_conversation(db_session, project, admin_user)
        ws = _seed_transform(db_session, project, "Seeded workspace")
        _open_tab(admin_client, conv, ws.id)

        seeded = admin_client.get(f"/api/research/conversations/{conv.id}/seed").json()

        assert [t["workspace_name"] for t in seeded["tabs"]] == ["Seeded workspace"]
