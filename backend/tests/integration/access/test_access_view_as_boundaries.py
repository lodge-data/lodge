"""View-as boundaries: whose session it is, how long it lasts, and what it may show.

A session is its administrator's alone and lasts only while they could start
it again. It never shows a marked record they are not cleared for, never lends
a viewed administrator's tenant authority, and a browser-native read can name
it only to read.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import insert, text
from sqlmodel import Session
from starlette.requests import Request

from backend.api.auth import tenant_capabilities
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions.view_as import guard, sessions
from backend.modules.permissions.view_as.principals import viewed_principal
from backend.modules.permissions.view_as.subjects import Subject, SubjectError, describe
from backend.tests.integration.access.test_access_change_sets import _as_person
from backend.tests.integration.access.test_access_change_sets import world as world  # noqa: F401
from backend.tests.integration.access.test_access_view_as import (
    _admin,
    _request,
    _row,
    _staged,
    _start,
)
from backend.tests.integration.access.test_access_view_as import coached as coached  # noqa: F401
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401


def test_session_is_only_for_the_administrator_who_started_it(engine, owner_engine, coached):
    f, ids, _ = coached
    started = _start(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))

    with Session(owner_engine) as session:
        assert sessions.resolve(session, started.token, _admin(f)).id == started.row.id
        with pytest.raises(sessions.SessionUnavailable):
            sessions.resolve(session, started.token, uuid.uuid4())
        with pytest.raises(sessions.SessionUnavailable):
            sessions.resolve(session, "not-a-token", _admin(f))


def test_session_stops_once_its_administrator_loses_the_authority(engine, owner_engine, coached):
    f, ids, _ = coached
    started = _start(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM tenant_role_grants WHERE user_id=:u"), {"u": _admin(f)}
        )

    with Session(owner_engine) as session:
        for admin in (_admin(f), None):
            with pytest.raises(sessions.SessionUnavailable, match="no longer administer"):
                sessions.resolve(session, started.token, admin)


def test_session_stops_once_its_administrator_is_deactivated(engine, owner_engine, coached):
    f, ids, _ = coached
    started = _start(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))
    with owner_engine.begin() as connection:
        connection.execute(text("UPDATE users SET is_active=false WHERE id=:u"), {"u": _admin(f)})

    with Session(owner_engine) as session, pytest.raises(sessions.SessionUnavailable):
        sessions.resolve(session, started.token, None)


def test_viewing_a_system_admin_never_passes_a_tenant_capability_gate(
    engine, owner_engine, coached, monkeypatch
):
    f, _, _ = coached
    operator = uuid.uuid4()
    with Session(owner_engine) as session:
        session.execute(
            insert(User.__table__).values(
                id=operator,
                tenant_id=f.tenant,
                email=f"op-{operator.hex}@example.test",
                display_name="Operator",
                is_admin=True,
            )
        )
        session.commit()
    started = _start(engine, owner_engine, f, Subject(kind="user", subject_id=str(operator)))
    with Session(owner_engine) as session:
        viewed = viewed_principal(session, _row(owner_engine, started.row.id))
    assert viewed is not None
    # Any manifest operation: the gate's admin branch is what is under test.
    monkeypatch.setattr(tenant_capabilities, "match_public_operation", lambda *_: {"scopes": []})
    gate = tenant_capabilities.require_project_confined_tenant_capability("security.audit.read")

    with tenant_scope(f.tenant), pytest.raises(HTTPException) as refused:
        gate(_request("GET", f"/api/projects/{f.project}"), viewed.user)

    assert refused.value.status_code == 403
    owner = AuthUser(
        user_id=str(operator),
        email="op@example.test",
        display_name="Operator",
        tenant_id=f.tenant,
        key_owner_is_admin=True,
        granted_project_ids=[f.project],
    )
    assert gate(_request("GET", f"/api/projects/{f.project}"), owner) is owner


def _marked_tuple(owner_engine, f, user_id: str) -> uuid.UUID:
    """A tuple carrying the fixture's marking, visible to ``user_id``."""
    with Session(owner_engine) as session:
        tuple_id = session.execute(
            text("SELECT lodge_intern_access_tuple(:p, '[]'::jsonb, ARRAY[CAST(:m AS uuid)])"),
            {"p": f.project, "m": f.marking},
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO principal_visible_tuples"
                "(tenant_id, project_id, principal_kind, principal_id, tuple_id) "
                "VALUES (:t, :p, 'user', :u, :tuple)"
            ),
            {"t": f.tenant, "p": f.project, "u": user_id, "tuple": tuple_id},
        )
        session.commit()
        return tuple_id


def test_a_view_never_shows_a_marking_its_administrator_is_not_cleared_for(
    engine, owner_engine, coached
):
    f, ids, _ = coached
    marked = _marked_tuple(owner_engine, f, ids["theo"])

    started = _start(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))

    row = _row(owner_engine, started.row.id)
    assert row.status == "ready", row.error
    assert marked in _staged(owner_engine, ids["theo"])
    assert marked not in _staged(owner_engine, str(row.id))
    assert row.withheld == 1
    assert sessions.as_json(row)["withheld"] == 1


def _browser_read(method: str, query: str) -> Request:
    return _request(method, "/api/projects/p/files/f/content", query.encode())


def test_a_browser_read_opens_only_its_administrators_session(engine, owner_engine, coached):
    f, ids, _ = coached
    started = _start(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))

    with Session(owner_engine) as session:
        marked = str(started.row.id)
        assert sessions.resolve_marked(session, marked, _admin(f)).id == started.row.id
        with pytest.raises(sessions.SessionUnavailable):
            sessions.resolve_marked(session, marked, uuid.uuid4())
        with pytest.raises(sessions.SessionUnavailable):
            sessions.resolve_marked(session, "not-an-id", _admin(f))


def test_a_request_runs_as_the_viewed_person_by_header_or_browser_marker(
    engine, owner_engine, coached
):
    f, ids, _ = coached
    started = _start(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))
    admin = AuthUser(user_id=str(_admin(f)), email="admin@example.test", display_name="Admin")
    by_header = Request(
        {
            "type": "http",
            "method": "GET",
            "path": f"/api/projects/{f.project}",
            "query_string": b"",
            "headers": [(sessions.HEADER.lower().encode(), started.token.encode())],
        }
    )
    by_marker = _browser_read("GET", f"{sessions.QUERY}={started.row.id}")

    with tenant_scope(f.tenant):
        viewed = [
            asyncio.run(guard.enter_from_request(request, admin))
            for request in (by_header, by_marker)
        ]

    assert [user.user_id for user in viewed] == [str(started.row.id)] * 2
    assert [user.view_as_user_id for user in viewed] == [ids["theo"]] * 2


def test_a_browser_read_marker_never_opens_a_write():
    admin = AuthUser(user_id=str(uuid.uuid4()), email="admin@example.test", display_name="Admin")

    with pytest.raises(HTTPException) as refused:
        asyncio.run(guard.enter_from_request(_browser_read("POST", "view_as=x"), admin))

    assert refused.value.status_code == 403
    assert refused.value.detail["message"] == "A view-as link opens reads only."
    assert asyncio.run(guard.enter_from_request(_browser_read("GET", ""), admin)) is admin


def test_a_refused_presentation_is_recorded_on_the_session_it_names(engine, owner_engine, coached):
    f, ids, _ = coached
    started = _start(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))

    with tenant_scope(f.tenant), pytest.raises(HTTPException) as refused:
        guard.open_session(started.token, uuid.uuid4(), _request("GET", "/api/projects/p"))

    assert refused.value.status_code == 403
    with Session(owner_engine) as session:
        events = session.execute(
            text("SELECT path, refused, detail FROM access_view_events WHERE session_id=:s"),
            {"s": started.row.id},
        ).all()
    assert [(path, was_refused) for path, was_refused, _ in events] == [("/api/projects/p", True)]
    assert "not yours" in events[0][2]["refused"]


def test_listings_name_only_the_linked_records_their_reader_can_open(engine, owner_engine, coached):
    f, ids, _ = coached
    athlete = uuid.UUID(ids["athletes"][1])
    started = _start(
        engine,
        owner_engine,
        f,
        Subject(kind="hypothetical_member", role_id=ids["manager_role"], entity_ids=(athlete,)),
    )
    row = _row(owner_engine, started.row.id)
    stranger = AccessPrincipal("user", str(uuid.uuid4()))

    with Session(owner_engine) as session:
        project = session.get(Project, f.project)
        assert (
            sessions.reader_label(session, project, row) == "An athlete manager linked to Athlete 2"
        )
    with tenant_scope(f.tenant), principal_scope(stranger), Session(engine) as session:
        label = sessions.reader_label(session, project, row)

    assert label == "An athlete manager linked to 1 record you cannot open"
    assert "Athlete 2" not in str(sessions.as_json(row, label=label))


def test_an_untenanted_project_never_views_another_tenants_person(owner_engine, coached):
    f, ids, _ = coached
    untenanted = Project(id=f.project, name="Legacy", owner_id=_admin(f), tenant_id=None)

    with Session(owner_engine) as session, pytest.raises(SubjectError):
        describe(session, untenanted, Subject(kind="user", subject_id=ids["theo"]))


def test_guest_viewers_need_a_live_app_of_the_project(engine, owner_engine, coached):
    f, ids, _ = coached
    with _as_person(engine, f) as session:
        project = session.get(Project, f.project)
        with pytest.raises(SubjectError, match="published app"):
            sessions.start(session, project, _admin(f), Subject(kind="hypothetical_guest"))
        with pytest.raises(SubjectError, match="not published"):
            sessions.start(
                session,
                project,
                _admin(f),
                Subject(kind="hypothetical_guest", publication_id=uuid.uuid4()),
            )
        session.rollback()
