"""The records that represent the caller, for apps that personalize.

Uses the coaching project of ``test_access_change_sets``: Theo (Athlete
manager) is linked to Coach T, who manages Athlete 1. Coach T is open to
every member; Athletes 2 and 3 are not readable by Theo. The administrator
who views as people is linked to records of their own, which must never reach
a view-as answer.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest
from fastapi import Response
from sqlalchemy import text
from sqlmodel import Session

from backend.api.access import linked_records as route
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.middleware.view_as_context import ViewAs, view_as_scope
from backend.modules.permissions.disclosure import public_disclosure
from backend.modules.permissions.view_as import guard
from backend.modules.permissions.view_as.linked_records import own_linked_entity_ids
from backend.modules.permissions.view_as.principals import viewed_principal
from backend.modules.permissions.view_as.subjects import Subject
from backend.tests.integration.access.test_access_change_sets import _run
from backend.tests.integration.access.test_access_change_sets import world as world  # noqa: F401
from backend.tests.integration.access.test_access_view_as import (
    _admin,
    _manager,
    _publish,
    _request,
    _row,
    _start,
)
from backend.tests.integration.access.test_access_view_as import coached as coached  # noqa: F401
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

pytestmark = pytest.mark.integration

_PATH = "/api/projects/{project}/access/me/linked-records"


def _link(owner_engine, f, kind: str, principal_id: str, *entity_ids) -> None:
    with owner_engine.begin() as connection:
        for entity_id in entity_ids:
            connection.execute(
                text(
                    "INSERT INTO access_principal_links(tenant_id, project_id, principal_kind, "
                    "principal_id, entity_id) VALUES (:t, :p, :kind, :id, :entity) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "t": f.tenant,
                    "p": f.project,
                    "kind": kind,
                    "id": principal_id,
                    "entity": entity_id,
                },
            )


@pytest.fixture
def linked(engine, owner_engine, coached):
    """Theo is also linked to Athlete 2; the administrator to Coach T and Athlete 3."""
    f, ids, _ = coached
    _link(owner_engine, f, "user", ids["theo"], ids["athletes"][1])
    _link(owner_engine, f, "user", str(_admin(f)), ids["coach"], ids["athletes"][2])
    return coached


def _member(user_id: str, tenant_id: uuid.UUID) -> AuthUser:
    return AuthUser(
        user_id=user_id,
        email=f"{user_id}@example.test",
        display_name="Member",
        principal_kind="user",
        tenant_id=tenant_id,
    )


@contextmanager
def _governed(engine, f, principal: AccessPrincipal, view: ViewAs | None = None):
    with (
        tenant_scope(f.tenant),
        principal_scope(principal),
        view_as_scope(view),
        Session(engine) as session,
    ):
        yield session


def _answer(monkeypatch, engine, f, user: AuthUser) -> list[dict]:
    """Run the route handler on the governed request session, as the API does."""
    monkeypatch.setattr(route, "get_session", lambda: Session(engine))
    request = _request("GET", _PATH.format(project=f.project))
    response = Response()
    body = route.my_linked_records(request, response, f.project, user)
    assert response.headers["Cache-Control"] == "private, no-store"
    return [record.model_dump() for record in body.linked_records]


def _viewed(engine, owner_engine, f, subject: Subject):
    started = _start(engine, owner_engine, f, subject)
    row = _row(owner_engine, started.row.id)
    assert row.status == "ready", row.error
    with Session(owner_engine) as session:
        viewed = viewed_principal(session, row)
    assert viewed is not None
    return viewed, ViewAs(row.id, row.project_id, row.admin_user_id, row.label)


def _coach(ids) -> dict:
    return {"entity_id": str(ids["coach"]), "entity_type": "coach", "name": "Coach T"}


def test_member_gets_their_own_readable_links_only(engine, linked, monkeypatch):
    f, ids, _ = linked
    theo = AccessPrincipal("user", ids["theo"])
    with _governed(engine, f, theo) as session:
        candidates = {str(value) for value in own_linked_entity_ids(session, f.project)}
    # Athlete 2 is linked but unreadable, so it is never disclosed.
    assert candidates == {str(ids["coach"]), ids["athletes"][1]}
    with _governed(engine, f, theo):
        answer = _answer(monkeypatch, engine, f, _member(ids["theo"], f.tenant))
    assert answer == [_coach(ids)]


def test_member_without_links_gets_an_empty_list(engine, linked, monkeypatch):
    f, ids, _ = linked
    with _governed(engine, f, AccessPrincipal("user", ids["vic"])):
        assert _answer(monkeypatch, engine, f, _member(ids["vic"], f.tenant)) == []


def test_hypothetical_persona_gets_its_given_records(engine, owner_engine, linked, monkeypatch):
    f, ids, _ = linked
    viewed, view = _viewed(engine, owner_engine, f, _manager(ids))
    with _governed(engine, f, viewed.database, view):
        assert _answer(monkeypatch, engine, f, viewed.user) == [_coach(ids)]


def test_hypothetical_persona_link_it_cannot_read_is_not_disclosed(
    engine, owner_engine, linked, monkeypatch
):
    f, ids, _ = linked
    # The administrator must open a record to give it to a persona: make them a Viewer.
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO project_members(id, tenant_id, project_id, user_id, role_id) "
                "VALUES (:id, :t, :p, :u, :r)"
            ),
            {"id": uuid.uuid4(), "t": f.tenant, "p": f.project, "u": _admin(f), "r": ids["viewer"]},
        )
    _run(owner_engine)
    # Linked to Athlete 1 but not to Coach T, so no rule lets it read Athlete 1.
    subject = Subject(
        kind="hypothetical_member",
        role_id=ids["manager_role"],
        entity_ids=(uuid.UUID(ids["athletes"][0]),),
    )
    viewed, view = _viewed(engine, owner_engine, f, subject)
    with _governed(engine, f, viewed.database, view) as session:
        assert own_linked_entity_ids(session, f.project) == [uuid.UUID(ids["athletes"][0])]
    with _governed(engine, f, viewed.database, view):
        assert _answer(monkeypatch, engine, f, viewed.user) == []


def test_unlinked_hypothetical_never_sees_the_administrators_links(
    engine, owner_engine, linked, monkeypatch
):
    f, ids, _ = linked
    viewed, view = _viewed(engine, owner_engine, f, _manager(ids, linked=False))
    with _governed(engine, f, viewed.database, view) as session:
        assert own_linked_entity_ids(session, f.project) == []
    with _governed(engine, f, viewed.database, view):
        assert _answer(monkeypatch, engine, f, viewed.user) == []


def test_real_user_persona_gets_the_viewed_persons_links_not_the_administrators(
    engine, owner_engine, linked, monkeypatch
):
    f, ids, _ = linked
    viewed, view = _viewed(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))
    with _governed(engine, f, viewed.database, view):
        assert _answer(monkeypatch, engine, f, viewed.user) == [_coach(ids)]

    viewed, view = _viewed(engine, owner_engine, f, Subject(kind="user", subject_id=ids["vic"]))
    with _governed(engine, f, viewed.database, view):
        # Vic reads every athlete and Coach T, but none of them is linked to Vic.
        assert _answer(monkeypatch, engine, f, viewed.user) == []


def test_the_route_is_a_read_view_as_admits():
    assert guard.refusal(_request("GET", _PATH.format(project=uuid.uuid4()))) is None


def test_view_as_answer_never_comes_from_another_project(engine, owner_engine, linked):
    f, ids, _ = linked
    viewed, view = _viewed(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))
    other = ViewAs(view.session_id, uuid.uuid4(), view.admin_user_id, view.label)
    with _governed(engine, f, viewed.database, other) as session:
        assert own_linked_entity_ids(session, f.project) == []


def test_published_app_viewers_get_their_readable_links(engine, owner_engine, linked):
    f, ids, _ = linked
    guest_id = str(uuid.uuid4())
    _link(owner_engine, f, "guest", guest_id, ids["coach"], ids["athletes"][1])
    with (
        _governed(
            engine, f, AccessPrincipal("guest", guest_id, viewer_project_id=f.project)
        ) as session,
        public_disclosure(),
    ):
        linked = own_linked_entity_ids(session, f.project)
        records = route.readable_linked_records(session, f.project, f.tenant, linked)
    assert [record.model_dump() for record in records] == [_coach(ids)]

    app = _publish(owner_engine, f)
    subject = Subject(kind="hypothetical_guest", entity_ids=(ids["coach"],), publication_id=app)
    viewed, view = _viewed(engine, owner_engine, f, subject)
    with _governed(engine, f, viewed.database, view) as session, public_disclosure():
        linked = own_linked_entity_ids(session, f.project)
        records = route.readable_linked_records(session, f.project, f.tenant, linked)
    assert [record.model_dump() for record in records] == [_coach(ids)]
