"""The shared editor saves complete, revision-checked model source under current policy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.modeling import ide_sessions
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.conftest import _token_for
from backend.tests.support.model_bundle_jobs import run_queued_bundle_jobs
from backend.tests.support.model_runner_fixtures import create_video_model

pytestmark = pytest.mark.integration


@pytest.fixture
def editor(admin_client: TestClient, project: Project, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "app_ide_shared_root", str(tmp_path))
    monkeypatch.setattr(settings, "app_ide_public_origin", "https://ide.lodge.test")
    monkeypatch.setattr(ide_sessions, "request_editor_flush", lambda *_a, **_k: "ok")
    model = create_video_model(admin_client, project)
    base = f"/api/models/{model['id']}"
    started = admin_client.post(
        f"{base}/source/start", json={"expected_revision": 0, "template": True}
    )
    assert started.status_code == 202, started.text
    run_queued_bundle_jobs()
    assert admin_client.get(started.headers["location"]).json()["status"] == "succeeded"
    opened = admin_client.post(f"{base}/ide-sessions", json={"expected_revision": 1})
    assert opened.status_code == 200, opened.text
    payload = opened.json()
    root = tmp_path / payload["id"]
    return base, f"{base}/ide-sessions/{payload['id']}", root


def test_editor_preserves_complete_model_files_and_source_revisions(admin_client, editor):
    base, url, root = editor
    workspace = root / "workspace"
    assert (workspace / "lodge-model.json").is_file()
    assert not (workspace / "src/main.tsx").exists()
    assert not (workspace / "package.json").exists()
    content = "# saved from VS Code\n" + "value = 42\n" * 2000
    (workspace / "notes.py").write_text(content)
    saved = admin_client.post(f"{url}/save")
    assert saved.status_code == 200, saved.text
    assert saved.json()["files"]["notes.py"] == content
    assert saved.json()["revision"] == 2
    assert admin_client.post(f"{url}/save").json()["revision"] == 2
    status = admin_client.get(url)
    assert status.status_code == 200 and status.json()["ready"] is False
    assert status.json()["workspace_revision"] == 2
    (workspace / "notes.py").unlink()
    removed = admin_client.post(f"{url}/save")
    assert removed.status_code == 200 and "notes.py" not in removed.json()["files"]
    assert removed.json()["revision"] == 3
    assert admin_client.delete(url).status_code == 204
    assert json.loads((root / "manifest.json").read_text())["revoked"] is True
    assert admin_client.get(url).status_code == 404
    assert admin_client.delete(url).status_code == 204
    assert admin_client.get(f"{base}/source").json()["revision"] == 3


def test_editor_refuses_stale_save_without_overwriting_files(admin_client, editor):
    base, url, root = editor
    (root / "workspace/mine.py").write_text("mine = 1\n")
    changed = admin_client.put(
        f"{base}/source/files/other.py", json={"content": "other = 2\n", "expected_revision": 1}
    )
    assert changed.status_code == 200
    stale = admin_client.post(f"{url}/save")
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "source_revision_conflict"
    assert (root / "workspace/mine.py").read_text() == "mine = 1\n"
    assert "mine.py" not in admin_client.get(f"{base}/source").json()["files"]


def test_editor_is_bound_to_actor_model_and_current_policy(
    admin_client, editor, normal_user: User, project
):
    _base, url, _root = editor
    other = create_video_model(admin_client, project, name="Other video model")
    session_id = url.rsplit("/", 1)[1]
    for method, suffix in [("get", ""), ("post", "/save"), ("delete", "")]:
        response = getattr(admin_client, method)(
            f"/api/models/{other['id']}/ide-sessions/{session_id}{suffix}"
        )
        assert response.status_code == (204 if method == "delete" else 404)
    admin_client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"
    assert admin_client.get(url).status_code in {403, 404}
    assert admin_client.post(f"{url}/save").status_code in {403, 404}
    assert admin_client.delete(url).status_code in {403, 404}


def test_editor_rejects_symlinks_and_keeps_the_previous_revision(admin_client, editor):
    base, url, root = editor
    (root / "workspace/linked.py").symlink_to(root / "manifest.json")
    refused = admin_client.post(f"{url}/save")
    assert refused.status_code == 422
    assert "regular" in refused.json()["detail"]["message"]
    assert admin_client.get(f"{base}/source").json()["revision"] == 1


def test_a_viewer_can_read_source_but_cannot_start_or_renew_an_editor(
    admin_client,
    editor,
    normal_user: User,
    project,
    db_session: Session,
):
    base, url, _ = editor
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    db_session.commit()
    admin_client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"
    assert admin_client.get(f"{base}/source").status_code == 200
    assert admin_client.post(f"{base}/ide-sessions", json={"expected_revision": 1}).status_code in {
        403,
        404,
    }
    assert admin_client.get(url).status_code in {403, 404}
    assert admin_client.post(f"{url}/save").status_code in {403, 404}


def test_another_project_editor_cannot_use_the_owners_session(
    admin_client, editor, normal_user, project, db_session
):
    base, url, _ = editor
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
        )
    )
    db_session.commit()
    admin_client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"
    own = admin_client.post(f"{base}/ide-sessions", json={"expected_revision": 1})
    assert own.status_code == 200, own.text
    assert admin_client.get(url).status_code == 404
    assert admin_client.post(f"{url}/save").status_code == 404
    assert admin_client.delete(url).status_code == 204
    assert admin_client.get(f"{base}/ide-sessions/{own.json()['id']}").status_code == 200


@pytest.mark.parametrize("gate", ["verify_project_irb_active", "verify_project_export_controls"])
def test_current_policies_gate_every_editor_operation(admin_client, editor, monkeypatch, gate):
    from backend.api.modeling import ide_routes

    base, url, _ = editor

    def deny(*args, **kwargs):
        raise HTTPException(status_code=403, detail="Project policy denied")

    monkeypatch.setattr(ide_routes, gate, deny)
    assert (
        admin_client.post(f"{base}/ide-sessions", json={"expected_revision": 1}).status_code == 403
    )
    assert admin_client.get(url).status_code == 403
    assert admin_client.post(f"{url}/save").status_code == 403
    assert admin_client.delete(url).status_code == 403
