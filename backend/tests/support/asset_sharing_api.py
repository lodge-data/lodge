"""Canonical sharing fixtures for HTTP tests using the savepoint parity harness."""

import os
from unittest.mock import patch

from sqlalchemy.orm import object_session
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.models.workspaces.app import AppWorkspace
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.governance_worker import drain
from backend.tests.support.database_roles import owner_role
from backend.workers import access_context


def authenticate(client, user):
    from backend.core.auth.tokens import issue_token_pair

    client.headers.update({"Authorization": f"Bearer {issue_token_pair(user).access_token}"})
    # Production requests use fresh sessions. Drop prior request identity-map
    # state so the parity harness cannot reuse a parent or child hidden by RLS.
    if session := object_session(user):
        session.expire_all()


def app(session, project):
    row = AppWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Restricted app",
        source_files={"src/App.tsx": "export default function App() { return null }"},
        source_directories=["src"],
        dependencies={},
        created_by=project.owner_id,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def member(session, project, user, role="viewer"):
    user.tenant_id = project.tenant_id
    session.add(user)
    add_member(session, project_id=project.id, user_id=user.id, role=role)
    session.commit()


def update(client, project, kind, asset_id, recipients, general_access="restricted"):
    base = f"/api/projects/{project.id}/assets/{kind}/{asset_id}/sharing"
    current = client.get(base)
    assert current.status_code == 200, current.text
    return client.put(
        base,
        json={
            "expected_revision": current.json()["revision"],
            "general_access": general_access,
            "recipients": recipients,
        },
    )


def restrict(client, session, project, kind, asset_id, recipients=(), general_access="restricted"):
    response = update(client, project, kind, asset_id, list(recipients), general_access)
    assert response.status_code == 200, response.text
    if response.json()["latest_job_id"]:
        # The API fixture owns an uncommitted outer transaction. Nested sessions
        # exercise the real dispatcher without pretending it is a real-commit
        # concurrency proof; dedicated sharing integration tests cover that.
        with (
            owner_role(session),
            principal_scope(None),
            patch.object(access_context, "_worker_pid", os.getpid()),
            access_context.scheduler_access_scope(),
        ):
            drain(
                lambda: Session(bind=session.get_bind(), join_transaction_mode="create_savepoint"),
                max_batches=10,
            )
    session.expire_all()
    return response


def recipient(user, role="viewer"):
    return {"principal_kind": "user", "principal_id": str(user.id), "role": role}
