from __future__ import annotations

import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

import backend.api.workspaces.snapshots as snapshots
from backend.models.projects.projects import Project
from backend.models.workspaces.network import NetworkWorkspace

pytestmark = pytest.mark.integration


def _seed_network_workspace(
    session: Session, project: Project, name: str = "Graph"
) -> NetworkWorkspace:
    row = NetworkWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name=name,
        source_type="entities",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


class TestWorkspaceSnapshotsApi:
    def test_create_persists_snapshot_with_user(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        ws = _seed_network_workspace(db_session, project)
        response = admin_client.post(
            "/api/workspace-snapshots",
            json={
                "workspace_kind": "network",
                "workspace_id": str(ws.id),
                "state": {"filter": "eng"},
            },
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["workspace_kind"] == "network"
        assert body["workspace_id"] == str(ws.id)
        assert body["state"] == {"filter": "eng"}
        assert body["created_by"] is not None

    def test_unknown_workspace_is_404(
        self,
        admin_client: TestClient,
        project: Project,
    ):
        response = admin_client.post(
            "/api/workspace-snapshots",
            json={
                "workspace_kind": "network",
                "workspace_id": str(uuid.uuid4()),
                "state": {},
            },
        )
        assert response.status_code == 404

    def test_list_returns_oldest_first(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        ws = _seed_network_workspace(db_session, project)
        for idx in ("A", "B", "C"):
            res = admin_client.post(
                "/api/workspace-snapshots",
                json={
                    "workspace_kind": "network",
                    "workspace_id": str(ws.id),
                    "state": {"step": idx},
                },
            )
            assert res.status_code == 201
            # Ensure distinct created_at even at millisecond resolution
            # so sort order is deterministic in the assertion below.
            time.sleep(0.01)

        listing = admin_client.get(
            f"/api/workspace-snapshots?workspace_kind=network&workspace_id={ws.id}",
        )
        assert listing.status_code == 200, listing.text
        steps = [row["state"]["step"] for row in listing.json()]
        assert steps == ["A", "B", "C"]

    def test_list_is_scoped_to_requested_workspace(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        ws_one = _seed_network_workspace(db_session, project, name="One")
        ws_two = _seed_network_workspace(db_session, project, name="Two")
        admin_client.post(
            "/api/workspace-snapshots",
            json={
                "workspace_kind": "network",
                "workspace_id": str(ws_one.id),
                "state": {"origin": "one"},
            },
        )
        admin_client.post(
            "/api/workspace-snapshots",
            json={
                "workspace_kind": "network",
                "workspace_id": str(ws_two.id),
                "state": {"origin": "two"},
            },
        )

        only_one = admin_client.get(
            f"/api/workspace-snapshots?workspace_kind=network&workspace_id={ws_one.id}",
        ).json()
        assert len(only_one) == 1
        assert only_one[0]["state"]["origin"] == "one"

    def test_limit_clamps_large_values(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        ws = _seed_network_workspace(db_session, project)
        response = admin_client.get(
            "/api/workspace-snapshots",
            params={
                "workspace_kind": "network",
                "workspace_id": str(ws.id),
                "limit": 10000,
            },
        )
        assert response.status_code == 422


class _PgError(Exception):
    def __init__(self, pgcode: str) -> None:
        super().__init__(pgcode)
        self.pgcode = pgcode


def _fail_first_insert(monkeypatch: pytest.MonkeyPatch, pgcode: str) -> list[object]:
    real_insert = snapshots._insert_snapshot
    attempts: list[object] = []

    def insert(body, user):
        attempts.append(body)
        if len(attempts) == 1:
            raise OperationalError("INSERT", {}, _PgError(pgcode))
        return real_insert(body, user)

    monkeypatch.setattr(snapshots, "_insert_snapshot", insert)
    return attempts


def _post_snapshot(client: TestClient, workspace: NetworkWorkspace):
    return client.post(
        "/api/workspace-snapshots",
        json={"workspace_kind": "network", "workspace_id": str(workspace.id), "state": {"a": 1}},
    )


class TestWorkspaceSnapshotLockRace:
    def test_a_deadlocked_insert_is_saved_on_retry(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ):
        ws = _seed_network_workspace(db_session, project)
        attempts = _fail_first_insert(monkeypatch, "40P01")

        response = _post_snapshot(admin_client, ws)

        assert response.status_code == 201, response.text
        assert len(attempts) == 2

    def test_other_database_errors_are_not_retried(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ):
        ws = _seed_network_workspace(db_session, project)
        attempts = _fail_first_insert(monkeypatch, "53300")

        with pytest.raises(OperationalError):
            _post_snapshot(admin_client, ws)
        assert len(attempts) == 1
