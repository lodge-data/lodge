"""A viewer credential does not wait on a lock held on the app's row.

Publishing, IDE saves and every history capture of an app hold ``FOR UPDATE``
on its ``app_workspaces`` row, a capture for as long as it waits on the
project's advisory lock. A credential that referenced the app through a
foreign key took ``FOR KEY SHARE`` on that row and waited too, so opening the
app stalled for as long as the capture did. Deleting an app still deletes its
credentials.

Two connections must see the same app, so these rows are committed by the
schema owner (a test's own rows stay inside its rolled-back transaction) and
removed afterwards.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import text

from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.project_read_world import add_project, add_user

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class CommittedApp:
    user_id: uuid.UUID
    project_id: uuid.UUID
    app_workspace_id: uuid.UUID


@pytest.fixture
def committed_app(owner_engine: Any) -> Iterator[CommittedApp]:
    app = CommittedApp(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    with owner_engine.begin() as owner:
        add_user(owner, app.user_id, DEFAULT_TEST_TENANT_ID)
        add_project(owner, app.project_id, DEFAULT_TEST_TENANT_ID, app.user_id)
        owner.execute(
            text(
                "INSERT INTO app_workspaces (id, project_id, tenant_id, name) "
                "VALUES (:w, :p, :t, 'Internal Ops')"
            ),
            {"w": app.app_workspace_id, "p": app.project_id, "t": DEFAULT_TEST_TENANT_ID},
        )
    try:
        yield app
    finally:
        with owner_engine.begin() as owner:
            owner.execute(
                text("DELETE FROM public_app_viewer_sessions WHERE user_id = :u"),
                {"u": app.user_id},
            )
            owner.execute(
                text("DELETE FROM app_workspaces WHERE id = :w"), {"w": app.app_workspace_id}
            )
            owner.execute(text("DELETE FROM projects WHERE id = :p"), {"p": app.project_id})
            owner.execute(text("DELETE FROM users WHERE id = :u"), {"u": app.user_id})


def _issue(connection: Any, app: CommittedApp) -> None:
    """The row ``issue_viewer_session`` inserts."""
    connection.execute(
        text(
            "INSERT INTO public_app_viewer_sessions (id, tenant_id, app_workspace_id, user_id, "
            "token_hash, host, expires_at, created_at, updated_at) "
            "VALUES (:id, :t, :w, :u, :hash, 'app.example.com', :expires, now(), now())"
        ),
        {
            "id": uuid.uuid4(),
            "t": DEFAULT_TEST_TENANT_ID,
            "w": app.app_workspace_id,
            "u": app.user_id,
            "hash": uuid.uuid4().hex,
            "expires": datetime.now(timezone.utc) + timedelta(minutes=10),
        },
    )


def _credentials(owner_engine: Any, app: CommittedApp) -> int:
    with owner_engine.connect() as owner:
        return owner.execute(
            text("SELECT count(*) FROM public_app_viewer_sessions WHERE app_workspace_id = :w"),
            {"w": app.app_workspace_id},
        ).scalar_one()


@pytest.mark.parametrize(
    "hold",
    [
        # A workspace snapshot of the app, before it waits on the project lock.
        "SELECT lodge_private.lock_history_source_rows('app_workspace', ARRAY[:w]::uuid[])",
        # Publishing and IDE saves (``lock_visible_app_workspace``).
        "SELECT 1 FROM app_workspaces WHERE id = :w FOR UPDATE",
    ],
)
def test_a_credential_is_issued_while_the_app_row_is_locked(
    owner_engine: Any, committed_app: CommittedApp, hold: str
) -> None:
    with owner_engine.connect() as holder, owner_engine.connect() as issuer:
        holder.execute(text(hold), {"w": committed_app.app_workspace_id})
        # Waiting on the held row fails this insert with a lock timeout.
        issuer.execute(text("SET lock_timeout = '2s'"))
        _issue(issuer, committed_app)
        issuer.commit()

    assert _credentials(owner_engine, committed_app) == 1


def test_deleting_the_app_deletes_its_credentials(
    owner_engine: Any, committed_app: CommittedApp
) -> None:
    with owner_engine.begin() as issuer:
        _issue(issuer, committed_app)
    assert _credentials(owner_engine, committed_app) == 1

    with owner_engine.begin() as owner:
        owner.execute(
            text("DELETE FROM app_workspaces WHERE id = :w"), {"w": committed_app.app_workspace_id}
        )

    assert _credentials(owner_engine, committed_app) == 0
