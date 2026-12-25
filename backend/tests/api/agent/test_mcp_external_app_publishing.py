"""MCP external app management keeps the ordinary publishing boundary."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.modules.permissions.members import add_member
from backend.tests.api.access.oauth_mcp_support import (
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,  # noqa: F401
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]
_SCOPE = "manage:external-apps"


def _rpc(client, key, method, params):
    response = client.post(
        "/api/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def _call(client, key, name, arguments):
    return _rpc(client, key, "tools/call", {"name": name, "arguments": arguments})


def _payload(result):
    assert not result["isError"], result
    return json.loads(result["content"][0]["text"])


@pytest.fixture
def rollback_request_session(db_session: Session, monkeypatch: pytest.MonkeyPatch):
    # The shared test-session fixture does not roll back a failed request on
    # context exit. A real session does; model that behavior for this route.
    class RequestSession:
        def __enter__(self):
            return db_session

        def __exit__(self, exc_type, _exc, _traceback):
            if exc_type:
                db_session.rollback()
            return False

    monkeypatch.setattr("backend.api.public_apps.external_apps.get_session", RequestSession)


def test_external_app_lifecycle_and_connection_scope(
    client: TestClient, db_session: Session, rollback_request_session
):

    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    other = make_project(db_session, admin)
    project_id = str(project.id)
    key = issue_key(db_session, admin, [_SCOPE], [project.id])
    old_key = issue_key(db_session, admin, ["read:apps", "write:apps"], [project.id])
    names = {t["name"] for t in _rpc(client, key, "tools/list", {})["tools"]}
    expected = {
        "list_external_apps",
        "register_external_app",
        "update_external_app",
        "update_external_app_access",
        "test_external_app_access",
        "revoke_external_app_route",
    }
    assert expected <= names
    assert not expected & {t["name"] for t in _rpc(client, old_key, "tools/list", {})["tools"]}
    args = {
        "project_id": project_id,
        "body": {
            "name": "Example",
            "allowed_origins": ["https://example.org"],
            "access": {"mode": "link"},
        },
    }
    assert _call(client, old_key, "register_external_app", args)["isError"]
    refused = _call(client, key, "register_external_app", args)
    assert refused["isError"]
    assert "Confirm it explicitly" in refused["content"][0]["text"]
    assert not _payload(_call(client, key, "list_external_apps", {"project_id": project_id}))[
        "apps"
    ]
    args["body"]["access"]["acknowledge_anonymous"] = True
    assert _call(client, key, "register_external_app", {**args, "project_id": str(other.id)})[
        "isError"
    ]
    app = _payload(_call(client, key, "register_external_app", args))
    assert app["app_id"].startswith("lapp_")
    from sqlmodel import select

    from backend.models.audit.logs import AuditLog

    events = db_session.exec(select(AuditLog).where(AuditLog.target_id == app["id"])).all()
    assert {event.event_type for event in events} >= {
        "external_app.registered",
        "public_app.access_changed",
    }
    assert all(event.details.get("api_key_id") for event in events)
    assert (
        _payload(_call(client, key, "list_external_apps", {"project_id": project_id}))["apps"][0][
            "id"
        ]
        == app["id"]
    )
    app_args = {"project_id": project_id, "external_app_id": app["id"]}
    updated = _payload(
        _call(client, key, "update_external_app", {**app_args, "body": {"name": "Renamed"}})
    )
    assert updated["name"] == "Renamed"
    access = _payload(
        _call(
            client,
            key,
            "update_external_app_access",
            {**app_args, "body": {"mode": "link", "acknowledge_anonymous": True}},
        )
    )
    assert access["mode"] == "link"
    assert not _call(client, key, "revoke_external_app_route", app_args)["isError"]
    assert not _payload(_call(client, key, "list_external_apps", {"project_id": project_id}))[
        "apps"
    ]


def test_external_publishing_still_requires_the_callers_tenant_capability(
    client: TestClient, db_session: Session
):
    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    editor = make_user(db_session)
    add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
    db_session.commit()
    key = issue_key(db_session, editor, [_SCOPE])
    result = _call(
        client,
        key,
        "register_external_app",
        {
            "project_id": str(project.id),
            "body": {"name": "Example", "access": {"mode": "link", "acknowledge_anonymous": True}},
        },
    )
    assert result["isError"]
    assert "tenant.integration.manage" in result["content"][0]["text"]


def test_project_scoped_hosted_publication_keeps_the_project_boundary(
    client: TestClient, db_session: Session
):
    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    other = make_project(db_session, admin)
    key = issue_key(db_session, admin, ["read:apps", "write:apps"], [project.id])
    other_key = issue_key(db_session, admin, ["read:apps", "write:apps"])

    def create(project_id, token):
        result = _call(
            client,
            token,
            "create_app_workspace",
            {"body": {"project_id": str(project_id), "name": "App"}},
        )
        return _payload(result)

    app = create(project.id, key)
    foreign = create(other.id, other_key)
    args = {"workspace_id": app["id"]}
    state = _payload(_call(client, key, "get_app_publication", args))
    assert state["can_manage"] is True
    body = {
        "revision": app["revision"],
        "javascript": 'export default function App() { return "public"; }',
        "css": "",
        "theme": {"mode": "light", "tone": "neutral", "tokens": {}},
    }
    published = _payload(_call(client, key, "publish_app", {**args, "body": body}))
    assert published["publication"]["token"]
    assert _call(client, key, "publish_app", {"workspace_id": foreign["id"], "body": body})[
        "isError"
    ]
    assert not _call(client, key, "unpublish_app", args)["isError"]


def test_registration_audit_failure_rolls_back_app_and_access(
    client: TestClient,
    db_session: Session,
    rollback_request_session,
    monkeypatch: pytest.MonkeyPatch,
):
    from backend.api.public_apps import external_apps
    from backend.core.ops.audit_log import AuditLogWriteError

    admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, admin)
    key = issue_key(db_session, admin, [_SCOPE], [project.id])
    original = external_apps.record_event
    failed = []

    def fail_registration(**kwargs):
        if kwargs["event_type"] == "external_app.registered":
            failed.append(kwargs["event_type"])
            raise AuditLogWriteError("audit unavailable")
        return original(**kwargs)

    monkeypatch.setattr(external_apps, "record_event", fail_registration)
    # The MCP layer answers with the route's 500 instead of raising through.
    result = _call(
        client,
        key,
        "register_external_app",
        {
            "project_id": str(project.id),
            "body": {
                "name": "Must roll back",
                "access": {"mode": "link", "acknowledge_anonymous": True},
            },
        },
    )
    assert result["isError"]
    assert result["content"][0]["text"].startswith("HTTP 500")
    assert failed == ["external_app.registered"]
    assert not _payload(_call(client, key, "list_external_apps", {"project_id": str(project.id)}))[
        "apps"
    ]
