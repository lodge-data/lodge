"""Viewing as someone on a branch: the session opens, reads, refuses writes and ends.

The session and its audit trail belong to the administrator, not to the branch
they have open, so every step works with a branch selected.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.auth import set_auth_provider
from backend.core.auth.local import LocalAuthProvider
from backend.core.auth.tokens import issue_token_pair
from backend.core.db import session as sessions_db
from backend.models.access.users import User
from backend.models.project_branches import ProjectBranch
from backend.modules.permissions.view_as import sessions
from backend.tests.integration.access.test_access_change_sets import _run
from backend.tests.integration.access.test_access_change_sets import world as world  # noqa: F401
from backend.tests.integration.access.test_access_view_as import _admin
from backend.tests.integration.access.test_access_view_as import coached as coached  # noqa: F401
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401


@pytest.fixture
def branch(owner_engine, coached) -> uuid.UUID:
    f, _, _ = coached
    with Session(owner_engine) as session:
        row = ProjectBranch(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Trial",
            created_by=_admin(f),
            clock_at=datetime.now(timezone.utc),
        )
        session.add(row)
        session.commit()
        branch_id = row.id
    yield branch_id
    with owner_engine.begin() as connection:
        connection.execute(text("DELETE FROM project_branches WHERE id=:b"), {"b": branch_id})


def test_a_person_is_viewed_on_a_branch_from_start_to_end(
    engine, owner_engine, coached, branch, client, monkeypatch
):
    def factory():
        return Session(engine)

    monkeypatch.setattr(sessions_db, "_session_factory", factory)
    monkeypatch.setattr(sessions_db, "_control_session_factory", factory)
    set_auth_provider(LocalAuthProvider(session_factory=factory))
    f, ids, _ = coached
    with Session(owner_engine) as session:
        token = issue_token_pair(session.get(User, _admin(f))).access_token
    client.headers.update(
        {
            "Authorization": f"Bearer {token}",
            "X-Tenant-Id": str(f.tenant),
            "X-Lodge-Project-Id": str(f.project),
            "X-Lodge-Branch-Id": str(branch),
        }
    )
    base = f"/api/admin/access/projects/{f.project}/view-as"

    started = client.post(base, json={"subject": {"kind": "user", "subject_id": ids["theo"]}})
    assert started.status_code == 201, started.text
    session_id = started.json()["id"]
    _run(owner_engine)

    viewing = {sessions.HEADER: started.json()["token"]}
    page = "/api/ontology/entities/page"
    query = {"project_id": str(f.project), "entity_type": "athlete"}
    read = client.get(page, params=query, headers=viewing)
    assert read.status_code == 200, read.text
    write = client.post(
        f"/api/projects/{f.project}/library/folders", json={"name": "x"}, headers=viewing
    )
    assert write.status_code == 403
    assert write.json()["detail"]["code"] == "view_as_read_only"

    ended = client.post(f"{base}/{session_id}/end")
    assert ended.status_code == 200, ended.text
    assert ended.json()["status"] == "ended"

    with Session(owner_engine) as session:
        events = session.execute(
            text("SELECT method, refused FROM access_view_events WHERE session_id=:s ORDER BY at"),
            {"s": session_id},
        ).all()
    assert [tuple(event) for event in events] == [("GET", False), ("POST", True)]
