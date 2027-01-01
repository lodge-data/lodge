from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.ontology.branch_scope import (
    selected_branch_scope,
    visible_scoped_row_or_none,
)
from backend.models.access.users import User
from backend.models.assets.versions import AssetVersion
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_ide import AppIdeSession
from backend.modules.app_workspaces import ide_sessions
from backend.modules.app_workspaces.ide_sessions import (
    create_ide_session,
    save_ide_session,
)
from backend.modules.app_workspaces.service import (
    DEFAULT_DEPENDENCIES,
    create_app_workspace,
    update_app_workspace,
)
from backend.modules.assets import AssetKind
from backend.modules.permissions import add_member

pytestmark = pytest.mark.integration

_BASE = "/api/app-workspaces"


def _create(admin_client: TestClient, project: Project) -> dict:
    response = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "name": "Project explorer"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_crud_uses_live_template_and_summary_omits_source(
    admin_client: TestClient,
    project: Project,
) -> None:
    created = _create(admin_client, project)
    assert created["revision"] == 1
    assert created["dependencies"] == DEFAULT_DEPENDENCIES
    assert "@lodge/sdk" in created["source_files"]["src/App.tsx"]
    assert "bg-background" in created["source_files"]["src/components/ui.tsx"]
    assert "#0b1020" not in created["source_files"]["src/styles.css"]
    assert created["source_directories"] == ["src", "src/components", "src/lib"]

    listed = admin_client.get(_BASE, params={"project_id": str(project.id)})
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [created["id"]]
    assert "source_files" not in listed.json()[0]
    assert "source_directories" not in listed.json()[0]
    assert "dependencies" not in listed.json()[0]

    fetched = admin_client.get(f"{_BASE}/{created['id']}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["source_files"] == created["source_files"]

    archived = admin_client.delete(f"{_BASE}/{created['id']}")
    assert archived.status_code == 204, archived.text
    assert admin_client.get(_BASE, params={"project_id": str(project.id)}).json() == []


def test_created_app_opens_as_a_seeded_conversation(
    admin_client: TestClient,
    project: Project,
) -> None:
    created = _create(admin_client, project)

    response = admin_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "app",
            "workspace_id": created["id"],
            "title": "build",
        },
    )

    assert response.status_code == 201, response.text
    conversation = response.json()
    assert conversation["project_id"] == str(project.id)
    assert conversation["seeded_workspace_kind"] == "app"
    assert conversation["seeded_workspace_id"] == created["id"]

    assert admin_client.delete(f"{_BASE}/{created['id']}").status_code == 204
    archived = admin_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "app",
            "workspace_id": created["id"],
        },
    )
    assert archived.status_code == 404


def test_diagnostics_require_the_exact_rendered_revision(
    admin_client: TestClient,
    project: Project,
) -> None:
    created = _create(admin_client, project)
    endpoint = f"{_BASE}/{created['id']}/diagnostics"

    current = admin_client.post(endpoint, json={"revision": created["revision"]})
    assert current.status_code == 202, current.text

    stale = admin_client.post(endpoint, json={"revision": created["revision"] + 1})
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == (
        "Preview diagnostics revision conflict: reported 2, current 1"
    )


def test_mounted_app_claims_the_agent_run_and_its_report_fulfils_it(
    admin_client: TestClient,
    admin_user: User,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _create(admin_client, project)
    workspace_id = uuid.UUID(created["id"])
    pending = {workspace_id: {"revision": created["revision"], "requested_at": 0.0}}
    claims: list[tuple[uuid.UUID, int, uuid.UUID]] = []
    fulfilled: list[tuple[uuid.UUID, int]] = []

    def claim(stored_id: uuid.UUID, revision: int, *, claimant: uuid.UUID) -> dict | None:
        claims.append((stored_id, revision, claimant))
        return pending.pop(stored_id, None)

    monkeypatch.setattr("backend.api.workspaces.app.claim_preview_request", claim)
    monkeypatch.setattr(
        "backend.api.workspaces.app.fulfil_preview_request",
        lambda stored_id, revision: fulfilled.append((stored_id, revision)),
    )
    endpoint = f"{_BASE}/{workspace_id}/preview-requests/claim"

    first = admin_client.post(endpoint)
    second = admin_client.post(endpoint)

    assert first.status_code == 200, first.text
    assert first.json() == {"request": {"revision": created["revision"], "steps": []}}
    assert second.json() == {"request": None}
    assert claims == [(workspace_id, created["revision"], admin_user.id)] * 2, (
        "only the scoped row's current revision may be claimed, by the caller"
    )

    reported = admin_client.post(
        f"{_BASE}/{workspace_id}/diagnostics", json={"revision": created["revision"]}
    )
    assert reported.status_code == 202, reported.text
    assert fulfilled == [(workspace_id, created["revision"])]


def test_claiming_a_run_answers_503_when_the_queue_is_unreachable(
    admin_client: TestClient,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _create(admin_client, project)

    def unreachable(_stored_id: uuid.UUID, _revision: int, *, claimant: uuid.UUID) -> dict | None:
        raise ConnectionError("redis down")

    monkeypatch.setattr("backend.api.workspaces.app.claim_preview_request", unreachable)

    response = admin_client.post(f"{_BASE}/{created['id']}/preview-requests/claim")

    assert response.status_code == 503, response.text


def test_material_patch_versions_complete_prior_state_and_rejects_stale_revision(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    created = _create(admin_client, project)
    workspace_id = uuid.UUID(created["id"])
    edited_files = dict(created["source_files"])
    edited_files["src/App.tsx"] = "export default function App() { return <main>Live</main>; }"

    updated = admin_client.patch(
        f"{_BASE}/{workspace_id}",
        json={
            "expected_revision": 1,
            "source_files": edited_files,
            "replace_source_files": True,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["revision"] == 2
    assert updated.json()["source_files"] == edited_files

    no_op = admin_client.patch(
        f"{_BASE}/{workspace_id}",
        json={
            "expected_revision": 2,
            "source_files": edited_files,
            "replace_source_files": True,
        },
    )
    assert no_op.status_code == 200, no_op.text
    assert no_op.json()["revision"] == 2

    db_session.expire_all()
    version = db_session.exec(
        select(AssetVersion).where(
            col(AssetVersion.asset_kind) == AssetKind.APP_WORKSPACE.value,
            col(AssetVersion.asset_id) == workspace_id,
        )
    ).one()
    assert version.snapshot == {
        "name": created["name"],
        "description": created["description"],
        "source_files": created["source_files"],
        "source_directories": created["source_directories"],
        "dependencies": created["dependencies"],
        "revision": 1,
    }

    stale = admin_client.patch(
        f"{_BASE}/{workspace_id}",
        json={"expected_revision": 1, "dependencies": {"react": "19.2.4"}},
    )
    assert stale.status_code == 409, stale.text
    unchanged = admin_client.get(f"{_BASE}/{workspace_id}").json()
    assert unchanged["revision"] == 2
    assert unchanged["dependencies"] == created["dependencies"]


def test_empty_directories_persist_and_create_a_versioned_revision(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    created = _create(admin_client, project)
    starting = created["source_directories"]
    directories = ["public", "public/generated", "public/generated/icons", *starting]
    updated = admin_client.patch(
        f"{_BASE}/{created['id']}",
        json={"expected_revision": 1, "source_directories": directories},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["revision"] == 2
    assert updated.json()["source_directories"] == directories

    fetched = admin_client.get(f"{_BASE}/{created['id']}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["source_directories"] == directories

    db_session.expire_all()
    version = db_session.exec(
        select(AssetVersion).where(
            col(AssetVersion.asset_kind) == AssetKind.APP_WORKSPACE.value,
            col(AssetVersion.asset_id) == uuid.UUID(created["id"]),
        )
    ).one()
    assert version.snapshot["source_directories"] == starting


def test_metadata_validation_is_shared_by_service_and_agent_entry_points(
    admin_client: TestClient,
    project: Project,
) -> None:
    created = _create(admin_client, project)
    blank_name = admin_client.patch(
        f"{_BASE}/{created['id']}",
        json={"name": "   "},
    )
    assert blank_name.status_code == 422
    long_description = admin_client.patch(
        f"{_BASE}/{created['id']}",
        json={"description": "x" * 4097},
    )
    assert long_description.status_code == 422


def test_create_rejects_missing_entry_and_unsafe_dependency(
    admin_client: TestClient,
    project: Project,
) -> None:
    missing_entry = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "name": "Broken",
            "source_files": {"src/App.tsx": "export default function App() {}"},
        },
    )
    assert missing_entry.status_code == 422

    unsafe_dependency = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "name": "Broken",
            "dependencies": {"react": "https://example.test/react.tgz"},
        },
    )
    assert unsafe_dependency.status_code == 422


def test_viewer_can_read_complete_source_but_cannot_mutate(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    workspace = create_app_workspace(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        name="Read only",
    )
    db_session.commit()

    fetched = user_client.get(f"{_BASE}/{workspace.id}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["source_files"]["src/main.tsx"]
    assert user_client.post(
        _BASE,
        json={"project_id": str(project.id), "name": "Denied"},
    ).status_code in {403, 404}
    assert user_client.patch(f"{_BASE}/{workspace.id}", json={"name": "Denied"}).status_code in {
        403,
        404,
    }
    assert user_client.delete(f"{_BASE}/{workspace.id}").status_code in {403, 404}
    assert user_client.post(f"{_BASE}/{workspace.id}/ide-sessions").status_code in {403, 404}
    assert user_client.post(f"{_BASE}/{workspace.id}/preview-requests/claim").status_code in {
        403,
        404,
    }


def test_cross_project_workspace_id_is_denied(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    other = Project(
        tenant_id=project.tenant_id,
        name="Other project",
        owner_id=project.owner_id,
    )
    db_session.add(other)
    db_session.flush()
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    workspace = create_app_workspace(
        db_session,
        project_id=other.id,
        tenant_id=other.tenant_id,
        actor_id=None,
        name="Secret",
    )
    db_session.commit()

    assert user_client.get(f"{_BASE}/{workspace.id}").status_code in {403, 404}
    denied_seed = user_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "app",
            "workspace_id": str(workspace.id),
        },
    )
    assert denied_seed.status_code == 404


def test_branch_updates_lock_only_the_current_working_copy(
    db_session: Session,
    project: Project,
) -> None:
    main = create_app_workspace(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        name="Branch app",
    )
    branches = [
        ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=f"App branch {index}",
            clock_at=datetime.now(timezone.utc),
        )
        for index in (1, 2)
    ]
    db_session.add_all(branches)
    db_session.commit()
    main_id = main.id

    branch_sources: list[dict[str, str]] = []
    working_ids: list[uuid.UUID] = []
    for index, branch in enumerate(branches, start=1):
        source = dict(main.source_files)
        source["src/App.tsx"] = f"export default () => <main>Branch {index}</main>;"
        branch_sources.append(source)
        with selected_branch_scope(branch.id):
            visible = visible_scoped_row_or_none(db_session, AppWorkspace, main_id)
            updated = update_app_workspace(
                db_session,
                workspace=visible,
                actor_id=project.owner_id,
                expected_revision=1,
                source_files=source,
            )
            db_session.commit()
            working_ids.append(updated.id)

    assert working_ids[0] != working_ids[1]
    for branch, expected_id, expected_source in zip(
        branches, working_ids, branch_sources, strict=True
    ):
        with selected_branch_scope(branch.id):
            visible = visible_scoped_row_or_none(db_session, AppWorkspace, main_id)
            assert visible.id == expected_id
            assert visible.source_files == expected_source

    with selected_branch_scope(None):
        persisted_main = visible_scoped_row_or_none(db_session, AppWorkspace, main_id)
        assert persisted_main.id == main_id
        assert persisted_main.revision == 1


def test_ide_session_materializes_replaces_generation_saves_and_stops(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "app_ide_shared_root", str(tmp_path))
    monkeypatch.setattr(settings, "app_ide_public_origin", "https://ide.lodge.test")
    monkeypatch.setattr(ide_sessions, "request_editor_flush", lambda *_args, **_kwargs: "ok")
    created = _create(admin_client, project)
    endpoint = f"{_BASE}/{created['id']}/ide-sessions"

    opened = admin_client.post(endpoint)
    assert opened.status_code == 200, opened.text
    payload = opened.json()
    parsed = urlsplit(payload["launch_url"])
    assert parsed.scheme == "https"
    assert parsed.netloc == "ide.lodge.test"
    assert parsed.path == f"/sessions/{payload['id']}/"
    raw_token = parse_qs(parsed.fragment)["exchange_token"][0]
    assert parsed.query == ""

    db_session.expire_all()
    ide_row = db_session.get(AppIdeSession, uuid.UUID(payload["id"]))
    assert ide_row is not None
    assert ide_row.exchange_token_hash == hashlib.sha256(raw_token.encode()).hexdigest()
    workspace_path = Path(ide_row.workspace_path)
    assert (workspace_path / "src/main.tsx").read_text() == created["source_files"]["src/main.tsx"]
    manifest_path = workspace_path.parent / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    assert manifest["schema"] == "lodge.app-ide-session.v1"
    assert manifest["exchange_token_hash"] == ide_row.exchange_token_hash
    assert manifest["revoked"] is False
    status_response = admin_client.get(f"{endpoint}/{payload['id']}")
    assert status_response.status_code == 200
    assert status_response.json()["ready"] is False
    runtime_path = workspace_path.parent / "runtime"
    runtime_path.mkdir()
    (runtime_path / "ready.json").write_text(
        json.dumps(
            {
                "schema": "lodge.app-ide-ready.v1",
                "session_id": payload["id"],
                "ready": True,
            }
        ),
        encoding="utf-8",
    )
    assert admin_client.get(f"{endpoint}/{payload['id']}").json()["ready"] is True

    (workspace_path / "src/App.tsx").write_text(
        "export default () => <main>Saved from IDE</main>;\n",
        encoding="utf-8",
    )
    materialize = ide_sessions.materialize_workspace

    def fail_materialization(*_args, **_kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(ide_sessions, "materialize_workspace", fail_materialization)
    failed_replacement = admin_client.post(endpoint)
    assert failed_replacement.status_code == 503
    assert failed_replacement.json()["detail"]["code"] == "app_ide_start_failed"
    db_session.expire_all()
    original_row = db_session.get(AppIdeSession, uuid.UUID(payload["id"]))
    assert original_row.status == "active"
    assert json.loads(manifest_path.read_text())["revoked"] is False
    monkeypatch.setattr(ide_sessions, "materialize_workspace", materialize)

    replacement = admin_client.post(endpoint)
    assert replacement.status_code == 200, replacement.text
    replacement_payload = replacement.json()
    assert replacement_payload["id"] != payload["id"]
    assert replacement_payload["launch_url"] != payload["launch_url"]
    assert json.loads(manifest_path.read_text())["revoked"] is True

    stale_stop = admin_client.delete(f"{endpoint}/{payload['id']}")
    assert stale_stop.status_code == 204
    replacement_path = tmp_path / replacement_payload["id"] / "workspace"
    assert "Saved from IDE" not in (replacement_path / "src/App.tsx").read_text()
    (replacement_path / "src/App.tsx").write_text(
        "export default () => <main>Saved from IDE</main>;\n",
        encoding="utf-8",
    )
    package_path = replacement_path / "package.json"
    package = json.loads(package_path.read_text(encoding="utf-8"))
    package_path.write_text('{"dependencies":{"react":"latest"}}', encoding="utf-8")
    invalid_package = admin_client.post(f"{endpoint}/{replacement_payload['id']}/save")
    assert invalid_package.status_code == 422
    assert invalid_package.json()["detail"]["code"] == "app_ide_workspace_invalid"
    package["dependencies"]["lodash"] = "4.17.21"
    package_path.write_text(json.dumps(package), encoding="utf-8")

    saved = admin_client.post(f"{endpoint}/{replacement_payload['id']}/save")
    assert saved.status_code == 200, saved.text
    assert saved.json()["revision"] == 2
    assert "Saved from IDE" in saved.json()["source_files"]["src/App.tsx"]
    assert saved.json()["dependencies"]["lodash"] == "4.17.21"

    stopped = admin_client.delete(f"{endpoint}/{replacement_payload['id']}")
    assert stopped.status_code == 204, stopped.text
    db_session.expire_all()
    ide_row = db_session.get(AppIdeSession, uuid.UUID(replacement_payload["id"]))
    assert ide_row.status == "stopped"
    assert ide_row.sync_status == "stopped"
    replacement_manifest = replacement_path.parent / "manifest.json"
    assert json.loads(replacement_manifest.read_text())["revoked"] is True


def test_branch_ide_save_creates_only_branch_working_copy(
    db_session: Session,
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "app_ide_shared_root", str(tmp_path))
    monkeypatch.setattr(settings, "app_ide_public_origin", "https://ide.lodge.test")
    monkeypatch.setattr(ide_sessions, "request_editor_flush", lambda *_args, **_kwargs: "ok")
    main = create_app_workspace(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        name="Branch IDE",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="IDE branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    main_id = main.id

    with selected_branch_scope(branch.id):
        visible = visible_scoped_row_or_none(db_session, AppWorkspace, main_id)
        launch = create_ide_session(
            db_session,
            workspace=visible,
            requested_workspace_id=main_id,
            actor_id=project.owner_id,
            parent_origin=None,
        )
        db_session.commit()
        app_path = Path(launch.row.workspace_path) / "src/App.tsx"
        app_path.write_text("export default () => <p>Saved in the IDE</p>;\n", encoding="utf-8")
        updated = save_ide_session(
            db_session,
            requested_workspace_id=main_id,
            session_id=launch.row.id,
            actor_id=project.owner_id,
        )
        db_session.commit()
        assert updated.id != main_id
        assert updated.project_branch_id == branch.id
        assert "Saved in the IDE" in updated.source_files["src/App.tsx"]

    with selected_branch_scope(None):
        persisted_main = visible_scoped_row_or_none(db_session, AppWorkspace, main_id)
        assert persisted_main.id == main_id
        assert persisted_main.revision == 1
        assert "Saved in the IDE" not in persisted_main.source_files["src/App.tsx"]


def test_ide_save_without_matching_editor_ack_does_not_persist(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "app_ide_shared_root", str(tmp_path))
    monkeypatch.setattr(settings, "app_ide_public_origin", "https://ide.lodge.test")
    monkeypatch.setattr(settings, "app_ide_save_ack_timeout_seconds", 0.02)
    created = _create(admin_client, project)
    endpoint = f"{_BASE}/{created['id']}/ide-sessions"
    opened = admin_client.post(endpoint)
    assert opened.status_code == 200, opened.text

    db_session.expire_all()
    ide_row = db_session.get(AppIdeSession, uuid.UUID(opened.json()["id"]))
    Path(ide_row.workspace_path, "src/App.tsx").write_text(
        "export default () => <main>Not acknowledged</main>;\n",
        encoding="utf-8",
    )
    denied = admin_client.post(f"{endpoint}/{ide_row.id}/save")
    assert denied.status_code == 504, denied.text
    assert denied.json()["detail"]["code"] == "app_ide_runtime_timeout"
    assert "Timed out" in denied.json()["detail"]["message"]

    unchanged = admin_client.get(f"{_BASE}/{created['id']}")
    assert unchanged.status_code == 200
    assert unchanged.json()["revision"] == 1
    assert "Not acknowledged" not in unchanged.json()["source_files"]["src/App.tsx"]
    db_session.expire_all()
    ide_row = db_session.get(AppIdeSession, ide_row.id)
    assert ide_row.sync_status == "failed"


def test_ide_session_records_its_custom_domain_parent_in_the_manifest(
    db_session: Session,
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "app_ide_shared_root", str(tmp_path))
    monkeypatch.setattr(settings, "app_ide_public_origin", "https://ide.lodge.test")
    workspace = create_app_workspace(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        name="Framed on a custom domain",
    )
    db_session.commit()

    launch = create_ide_session(
        db_session,
        workspace=workspace,
        requested_workspace_id=workspace.id,
        actor_id=project.owner_id,
        parent_origin="https://app.acme.example",
    )
    db_session.commit()

    manifest = json.loads((Path(launch.row.workspace_path).parent / "manifest.json").read_text())
    assert manifest["parent_origin"] == "https://app.acme.example"
    assert launch.row.parent_origin == "https://app.acme.example"


def test_only_the_workspace_tenants_domain_becomes_an_editor_parent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api.workspaces import app_ide_sessions as route
    from backend.enterprise.tenants.request_host import HostTenant

    own_tenant, other_tenant = uuid.uuid4(), uuid.uuid4()
    host = HostTenant(
        tenant_id=own_tenant,
        domain_id=uuid.uuid4(),
        domain="app.acme.example",
        origin="https://app.acme.example",
    )
    monkeypatch.setattr(route, "resolve_request_host_tenant", lambda _request: host)
    assert route._editor_parent_origin(object(), own_tenant) == "https://app.acme.example"
    assert route._editor_parent_origin(object(), other_tenant) is None
    monkeypatch.setattr(route, "resolve_request_host_tenant", lambda _request: None)
    assert route._editor_parent_origin(object(), own_tenant) is None
