"""Hosted app publication builds run the actual compiler behind the MCP boundary."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.tests.api.access.oauth_mcp_support import (
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,  # noqa: F401
    session_headers,
)
from backend.tests.api.agent.test_mcp_external_app_publishing import _call, _payload

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


@pytest.fixture
def build_worker(monkeypatch, session_factory):
    from backend.workers import runtime
    from backend.workers.app_build import build_public_app

    monkeypatch.setattr(runtime, "get_session", session_factory)
    queued = []
    monkeypatch.setattr(build_public_app, "send", lambda job_id: queued.append(job_id))
    return build_public_app, queued


def _create(client, key, project):
    return _payload(
        _call(
            client,
            key,
            "create_app_workspace",
            {
                "body": {
                    "project_id": str(project.id),
                    "name": "Compiled app",
                    "source_files": {
                        "src/main.tsx": "export default function App() { return null; }"
                    },
                    "dependencies": {},
                }
            },
        )
    )


def _start(client, key, app):
    return _payload(
        _call(
            client,
            key,
            "start_app_publication_build",
            {
                "workspace_id": app["id"],
                "body": {"revision": app["revision"]},
            },
        )
    )


@pytest.mark.parametrize("interruption", ["Shutdown", "TimeLimitExceeded"])
def test_interrupted_build_records_failure(
    client: TestClient, db_session: Session, build_worker, monkeypatch, interruption
):
    from dramatiq import middleware

    from backend.models.connectors.ingestion_jobs import IngestionJob
    from backend.workers import app_build

    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    key = issue_key(db_session, admin, ["read:apps", "write:apps"], [project.id])
    build = _start(client, key, _create(client, key, project))
    actor, _ = build_worker
    error_type = getattr(middleware, interruption)

    def interrupt(*args, **kwargs):
        raise error_type()

    monkeypatch.setattr(app_build, "compile_saved_app", interrupt)
    with pytest.raises(error_type):
        actor.fn(build["job_id"])

    db_session.expire_all()
    job = db_session.get(IngestionJob, uuid.UUID(build["job_id"]))
    assert job is not None
    assert job.status == "failed"
    assert job.result_details["phase"] == "failed"
    assert job.completed_at is not None


def test_build_restores_main_and_rejects_branch_owned_app(
    client: TestClient, db_session: Session, build_worker, monkeypatch
):
    from datetime import datetime, timezone

    from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
    from backend.models.connectors.ingestion_jobs import IngestionJob
    from backend.models.project_branches import ProjectBranch
    from backend.models.workspaces.app import AppWorkspace
    from backend.modules.app_workspaces.service import update_app_workspace
    from backend.workers import app_build

    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    key = issue_key(db_session, admin, ["read:apps", "write:apps"], [project.id])
    app = _create(client, key, project)
    build = _start(client, key, app)
    actor, _ = build_worker
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Other branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    main_id = uuid.UUID(app["id"])
    main = db_session.get(AppWorkspace, main_id)
    with selected_branch_scope(branch.id):
        branch_app = update_app_workspace(
            db_session,
            workspace=main,
            actor_id=admin.id,
            expected_revision=app["revision"],
            source_files={"src/main.tsx": "export default function App() { return 2; }"},
        )
        db_session.commit()
        branch_id = branch_app.id
        assert branch_id != main_id

    seen_scopes = []

    def compile_in_scope(*args, **kwargs):
        seen_scopes.append(current_project_branch_id())
        return {"warnings": [], "files": {}}

    monkeypatch.setattr(app_build, "compile_saved_app", compile_in_scope)
    with selected_branch_scope(branch.id):
        actor.fn(build["job_id"])
    assert seen_scopes == [None]

    job = db_session.get(IngestionJob, uuid.UUID(build["job_id"]))
    db_session.refresh(job)
    job.status = "pending"
    job.result_details = {**job.result_details, "workspace_id": str(branch_id)}
    db_session.add(job)
    db_session.commit()
    with selected_branch_scope(branch.id):
        actor.fn(build["job_id"])
    db_session.refresh(job)
    assert job.status == "failed"
    assert seen_scopes == [None]


def test_build_publish_and_idempotent_retry(client: TestClient, db_session: Session, build_worker):
    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    key = issue_key(db_session, admin, ["read:apps", "write:apps", "read:documents"], [project.id])
    app = _create(client, key, project)
    build = _start(client, key, app)
    actor, queued = build_worker
    assert queued == [build["job_id"]]
    args = {"workspace_id": app["id"], "job_id": build["job_id"]}
    assert _payload(_call(client, key, "get_app_publication_build", args))["status"] == "pending"
    from backend.core.agent.goal_wait_kinds import WAIT_KIND_CONNECTOR_IMPORT, WaitScope
    from backend.core.agent.goal_wait_subjects import load_subject_states, probe_subject
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.models.connectors.ingestion_jobs import IngestionJob

    job_id = uuid.UUID(build["job_id"])
    scope = WaitScope(project.id, project.tenant_id)
    with principal_scope(AccessPrincipal("user", str(admin.id))):
        assert db_session.get(IngestionJob, job_id) is not None
        assert not probe_subject(db_session, WAIT_KIND_CONNECTOR_IMPORT, job_id, scope).exists
        assert not load_subject_states(
            db_session, {WAIT_KIND_CONNECTOR_IMPORT: {(project.id, job_id)}}, {project.id: scope}
        )
    for path in ("home", "active-work"):
        response = client.get(
            f"/api/projects/{project.id}/activity/{path}", headers=session_headers(admin)
        )
        assert response.status_code == 200, response.text
        assert build["job_id"] not in response.text
    from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope

    inherited_branch = uuid.uuid4()
    with selected_branch_scope(inherited_branch):
        actor.fn(build["job_id"])
        assert current_project_branch_id() == inherited_branch
    ready = _payload(_call(client, key, "get_app_publication_build", args))
    assert ready["status"] == "complete", ready.get("error")
    assert "output" not in ready
    db_session.expire_all()
    stored = db_session.get(IngestionJob, job_id).result_details
    assert stored["encrypted_output"]
    assert "export default function App" not in str(stored)
    # A build that names no theme follows each viewer's light or dark mode.
    assert stored["theme"] == {
        "mode": "system",
        "tone": "neutral",
        "tokens": {},
        "default_appearance": "system",
    }
    headers = session_headers(admin)
    assert client.get(f"/api/jobs/{build['job_id']}", headers=headers).status_code == 404
    listed = client.get("/api/jobs", params={"project_id": str(project.id)}, headers=headers)
    assert listed.status_code == 200
    assert all(row["id"] != build["job_id"] for row in listed.json())
    another_admin = make_user(db_session, is_admin=True)
    another_key = issue_key(db_session, another_admin, ["read:apps", "write:apps"], [project.id])
    assert _call(client, another_key, "get_app_publication_build", args)["isError"]
    publication = _payload(_call(client, key, "publish_app_publication_build", args))
    assert publication["publication"]["revision"] == app["revision"]
    assert publication["publication"]["token"]
    assert publication["url"].endswith("/a/" + publication["publication"]["token"])
    from backend.models.workspaces.app_publications import PublicAppPublication

    db_session.expire_all()
    published = db_session.get(PublicAppPublication, uuid.UUID(publication["publication"]["id"]))
    assert published is not None and published.theme["mode"] == "system"
    from sqlmodel import select

    from backend.models.audit.logs import AuditLog

    events = db_session.exec(select(AuditLog).where(AuditLog.target_id == app["id"])).all()
    assert any(
        event.event_type == "public_app.published" and event.details.get("api_key_id")
        for event in events
    )
    assert _payload(_call(client, key, "get_app_publication_build", args))["status"] == "published"
    assert _payload(_call(client, key, "publish_app_publication_build", args)) == publication


def test_cancel_and_revision_conflicts(client: TestClient, db_session: Session, build_worker):
    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    key = issue_key(db_session, admin, ["read:apps", "write:apps"], [project.id])
    app = _create(client, key, project)
    actor, queued = build_worker
    first = _start(client, key, app)
    args = {"workspace_id": app["id"], "job_id": first["job_id"]}
    assert (
        _payload(_call(client, key, "cancel_app_publication_build", args))["status"] == "cancelled"
    )
    actor.fn(first["job_id"])
    assert _payload(_call(client, key, "get_app_publication_build", args))["status"] == "cancelled"
    second = _start(client, key, app)
    changed = _payload(
        _call(
            client,
            key,
            "update_app_workspace",
            {
                "workspace_id": app["id"],
                "body": {
                    "expected_revision": app["revision"],
                    "files_upsert": {"src/main.tsx": "export default function App() { return 1; }"},
                },
            },
        )
    )
    actor.fn(second["job_id"])
    second_args = {"workspace_id": app["id"], "job_id": second["job_id"]}
    failed = _payload(_call(client, key, "get_app_publication_build", second_args))
    assert failed["status"] == "failed" and "changed" in failed["error"]
    assert _call(client, key, "publish_app_publication_build", second_args)["isError"]
    assert changed["revision"] > app["revision"]


def test_revoked_app_audience_cannot_read_or_cancel_its_build(
    client: TestClient, db_session: Session, build_worker
):
    from backend.tests.support.guest_access import define_dimension, restrict_record

    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    key = issue_key(db_session, admin, ["read:apps", "write:apps"], [project.id])
    app = _create(client, key, project)
    build = _start(client, key, app)
    dimension = define_dimension(db_session, project, "build-audience", ["restricted"])
    restrict_record(db_session, dimension, "app_workspaces", uuid.UUID(app["id"]), "restricted")
    db_session.commit()
    args = {"workspace_id": app["id"], "job_id": build["job_id"]}
    assert _call(client, key, "get_app_publication_build", args)["isError"]
    assert _call(client, key, "cancel_app_publication_build", args)["isError"]


def test_change_after_build_refuses_publication(
    client: TestClient, db_session: Session, build_worker
):
    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    key = issue_key(db_session, admin, ["read:apps", "write:apps"], [project.id])
    app = _create(client, key, project)
    build = _start(client, key, app)
    actor, _ = build_worker
    actor.fn(build["job_id"])
    args = {"workspace_id": app["id"], "job_id": build["job_id"]}
    assert _payload(_call(client, key, "get_app_publication_build", args))["status"] == "complete"
    _payload(
        _call(
            client,
            key,
            "update_app_workspace",
            {
                "workspace_id": app["id"],
                "body": {
                    "expected_revision": app["revision"],
                    "files_upsert": {"src/main.tsx": "export default function App() { return 2; }"},
                },
            },
        )
    )
    result = _call(client, key, "publish_app_publication_build", args)
    assert result["isError"] and "revision" in result["content"][0]["text"].lower()


def test_build_publish_releases_evidence_and_the_agent_can_withdraw_it(
    client: TestClient, db_session: Session, build_worker
):
    from backend.tests.support.document_citation_fixtures import make_paged_document

    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    paged = make_paged_document(db_session, project)
    db_session.commit()
    key = issue_key(db_session, admin, ["read:apps", "write:apps", "read:documents"], [project.id])
    app = _create(client, key, project)
    build = _start(client, key, app)
    actor, _ = build_worker
    actor.fn(build["job_id"])
    args = {
        "workspace_id": app["id"],
        "job_id": build["job_id"],
        "body": {"evidence_document_ids": [str(paged.id)]},
    }
    published = _payload(_call(client, key, "publish_app_publication_build", args))
    released = published["publication"]["evidence_documents"]
    assert [(d["document_id"], d["released"]) for d in released] == [(str(paged.id), True)]
    withdrawn = _payload(
        _call(
            client,
            key,
            "update_publication_evidence_documents",
            {"workspace_id": app["id"], "body": {"evidence_document_ids": []}},
        )
    )
    assert withdrawn["publication"]["evidence_documents"] == []
    current = _payload(_call(client, key, "get_app_publication", {"workspace_id": app["id"]}))
    assert current["publication"]["evidence_documents"] == []
    apps_only = issue_key(db_session, admin, ["read:apps", "write:apps"], [project.id])
    refused = _call(
        client,
        apps_only,
        "update_publication_evidence_documents",
        {"workspace_id": app["id"], "body": {"evidence_document_ids": [str(paged.id)]}},
    )
    assert refused["isError"]
    unknown = _call(
        client,
        key,
        "update_publication_evidence_documents",
        {"workspace_id": app["id"], "body": {"evidence_document_ids": [], "extra": True}},
    )
    assert unknown["isError"]
    after = _payload(_call(client, key, "get_app_publication", {"workspace_id": app["id"]}))
    assert after["publication"]["evidence_documents"] == []


def test_build_publish_refuses_fields_outside_the_selection(
    client: TestClient, db_session: Session, build_worker
):
    from backend.api.public_apps.builds import AppBuildPublish

    with pytest.raises(ValueError):
        AppBuildPublish.model_validate({"javascript": "alert(1)"})
    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    key = issue_key(db_session, admin, ["read:apps", "write:apps"], [project.id])
    app = _create(client, key, project)
    build = _start(client, key, app)
    actor, _ = build_worker
    actor.fn(build["job_id"])
    args = {"workspace_id": app["id"], "job_id": build["job_id"], "body": {"css": "x"}}
    assert _call(client, key, "publish_app_publication_build", args)["isError"]


def test_scheduler_recovers_stale_builds_and_expires_bundles(
    client: TestClient, db_session: Session, build_worker, monkeypatch
):
    from datetime import datetime, timedelta, timezone

    from backend.models.connectors.ingestion_jobs import IngestionJob
    from backend.workers.app_build import build_public_app, recover_app_builds

    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    key = issue_key(db_session, admin, ["read:apps", "write:apps"], [project.id])
    app = _create(client, key, project)
    build = _start(client, key, app)
    job = db_session.get(IngestionJob, uuid.UUID(build["job_id"]))
    job.updated_at = datetime.now(timezone.utc) - timedelta(minutes=3)
    db_session.add(job)
    db_session.commit()
    redelivered = []
    monkeypatch.setattr(
        build_public_app, "send_with_options", lambda **kwargs: redelivered.append(kwargs)
    )
    from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope

    inherited_branch = uuid.uuid4()
    with selected_branch_scope(inherited_branch):
        assert recover_app_builds(db_session) == 1
        assert current_project_branch_id() == inherited_branch
    assert redelivered[0]["args"] == (build["job_id"],)
    job.status = "running"
    job.started_at = datetime.now(timezone.utc) - timedelta(minutes=11)
    db_session.add(job)
    db_session.commit()
    assert recover_app_builds(db_session) == 1
    assert job.status == "failed" and "worker stopped" in job.error_message

    job.status = "complete"
    job.completed_at = datetime.now(timezone.utc) - timedelta(days=8)
    job.result_details = {**job.result_details, "encrypted_output": "discard"}
    db_session.add(job)
    db_session.commit()
    assert recover_app_builds(db_session) == 1
    assert job.status == "expired" and "encrypted_output" not in job.result_details
