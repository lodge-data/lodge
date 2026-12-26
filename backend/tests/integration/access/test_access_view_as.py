"""View-as: an administrator sees the project exactly as someone else, read only.

Uses the coaching project of ``test_access_change_sets``: after the change is
approved, Theo (Athlete manager, linked to Coach T) opens one athlete, a
Viewer opens all three. A hypothetical person given the same role and link
must open exactly what Theo opens, through row security, without any grant,
link or membership being written for them.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session
from starlette.requests import Request

from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.middleware.view_as_context import ViewAs, view_as_scope
from backend.models.access.guests import Guest, PrincipalRecordLink
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.view_as import AccessViewSession
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.permissions.data_access import work
from backend.modules.permissions.role_definitions import RoleInUseError
from backend.modules.permissions.role_deletion import delete_role, grant_count
from backend.modules.permissions.view_as import guard, personas, sessions
from backend.modules.permissions.view_as.invited import linked_guests
from backend.modules.permissions.view_as.linked_records import own_linked_entity_ids
from backend.modules.permissions.view_as.principals import viewed_principal
from backend.modules.permissions.view_as.subjects import Subject, SubjectError
from backend.tests.integration.access.test_access_change_sets import (
    _as_person,
    _decide,
    _draft,
    _operations,
    _preview,
    _run,
)
from backend.tests.integration.access.test_access_change_sets import world as world  # noqa: F401
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

_GRANT_TABLES = ("access_principal_grants", "access_principal_links", "project_members")


@pytest.fixture
def coached(engine, owner_engine, world):
    """The coaching project after its access change was approved."""
    f, ids, _ = world
    role_id = uuid.uuid4()
    change_id, _ = _draft(engine, f, _operations(f, ids, role_id))
    _preview(owner_engine, f, change_id)
    _decide(engine, owner_engine, f, change_id, "approve")
    _grant_access_administration(owner_engine, f)
    _run(owner_engine)
    yield f, {**ids, "manager_role": role_id}, engine
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM tenant_role_grants WHERE tenant_id=:t"), {"t": f.tenant}
        )
        connection.execute(
            text("DELETE FROM role_definitions WHERE tenant_id=:t AND key LIKE 'view_as_admin_%'"),
            {"t": f.tenant},
        )
        for table in (
            "access_view_events",
            "access_view_sessions",
            "access_personas",
            "public_app_publications",
            "app_workspaces",
        ):
            connection.execute(text(f"DELETE FROM {table} WHERE project_id=:p"), {"p": f.project})


def _admin(f) -> uuid.UUID:
    return uuid.UUID(f.principal.principal_id)


def _grant_access_administration(owner_engine, f) -> None:
    """Give the fixture's person what starting a session requires."""
    with Session(owner_engine) as session:
        role = RoleDefinition(
            tenant_id=f.tenant,
            project_id=None,
            scope="tenant",
            key=f"view_as_admin_{uuid.uuid4().hex[:8]}",
            name="Access administrator",
            description="Administers access.",
            capabilities=[sessions.ADMINISTER],
            builtin=False,
            public_label="member",
            grants_project_read=False,
        )
        session.add(role)
        session.flush()
        session.add(TenantRoleGrant(tenant_id=f.tenant, user_id=_admin(f), role_id=role.id))
        session.commit()


def _start(engine, owner_engine, f, subject: Subject) -> sessions.Started:
    with _as_person(engine, f) as session:
        started = sessions.start(session, session.get(Project, f.project), _admin(f), subject)
        session.commit()
        session.refresh(started.row)
        session.expunge(started.row)
    _run(owner_engine)
    return started


def _row(owner_engine, session_id: uuid.UUID) -> AccessViewSession:
    with Session(owner_engine) as session:
        row = session.get(AccessViewSession, session_id)
        assert row is not None
        session.expunge(row)
        return row


@contextmanager
def _viewing(engine, f, row: AccessViewSession, principal: AccessPrincipal):
    view = ViewAs(row.id, row.project_id, row.admin_user_id, row.label)
    with (
        tenant_scope(f.tenant),
        principal_scope(principal),
        view_as_scope(view),
        Session(engine) as session,
    ):
        yield session


def _athletes(session: Session, f) -> set[str]:
    return set(
        session.execute(
            text("SELECT id::text FROM entities WHERE project_id=:p AND entity_type='athlete'"),
            {"p": f.project},
        ).scalars()
    )


def _grant_rows(owner_engine, f) -> dict[str, int]:
    with Session(owner_engine) as session:
        return {
            table: session.execute(
                text(f"SELECT count(*) FROM {table} WHERE project_id=:p"), {"p": f.project}
            ).scalar_one()
            for table in _GRANT_TABLES
        }


def _manager(ids, *, linked: bool = True, **extra) -> Subject:
    return Subject(
        kind="hypothetical_member",
        role_id=ids["manager_role"],
        entity_ids=(ids["coach"],) if linked else (),
        **extra,
    )


def _request(method: str, path: str, query: bytes = b"") -> Request:
    return Request(
        {"type": "http", "method": method, "path": path, "query_string": query, "headers": []}
    )


def test_hypothetical_member_reads_exactly_what_the_real_one_does(engine, owner_engine, coached):
    f, ids, _ = coached
    before = _grant_rows(owner_engine, f)

    started = _start(engine, owner_engine, f, _manager(ids))

    row = _row(owner_engine, started.row.id)
    assert row.status == "ready", row.error
    assert row.label == "An athlete manager linked to Coach T"
    viewed = viewed_principal(Session(owner_engine), row)
    assert viewed is not None and viewed.database == AccessPrincipal(
        "user", str(row.id), viewer_project_id=row.project_id
    )
    with _viewing(engine, f, row, viewed.database) as session:
        assert _athletes(session, f) == {ids["athletes"][0]}
    with _viewing(engine, f, row, AccessPrincipal("user", ids["theo"])) as session:
        assert _athletes(session, f) == {ids["athletes"][0]}
    assert _grant_rows(owner_engine, f) == before


def test_hypothetical_without_the_link_opens_no_athlete(engine, owner_engine, coached):
    f, ids, _ = coached

    started = _start(engine, owner_engine, f, _manager(ids, linked=False))

    row = _row(owner_engine, started.row.id)
    with _viewing(engine, f, row, AccessPrincipal("user", str(row.id))) as session:
        assert _athletes(session, f) == set()


def test_hypothetical_resolves_to_the_role_inside_the_project(engine, owner_engine, coached):
    f, ids, _ = coached
    started = _start(engine, owner_engine, f, _manager(ids))
    row = _row(owner_engine, started.row.id)
    with Session(owner_engine) as session:
        viewed = viewed_principal(session, row)
        assert viewed is not None
        authz = resolve_project_authz(session, f.project, viewed.user)
        other = resolve_project_authz(session, uuid.uuid4(), viewed.user)
    assert authz is not None and authz.source == "view_as"
    assert "project.read" in authz.capabilities
    assert "project.member.manage" not in authz.capabilities
    assert other is None


def test_view_as_transactions_are_read_only(engine, owner_engine, coached):
    f, ids, _ = coached
    started = _start(engine, owner_engine, f, _manager(ids))
    row = _row(owner_engine, started.row.id)

    with _viewing(engine, f, row, AccessPrincipal("user", str(row.id))) as session:
        with pytest.raises(DBAPIError) as caught:
            session.execute(
                text("UPDATE entities SET canonical_name = 'x' WHERE id = CAST(:id AS uuid)"),
                {"id": ids["athletes"][0]},
            )
            session.flush()
    assert getattr(caught.value.orig, "pgcode", None) == "25006"
    with Session(owner_engine) as session:
        name = session.execute(
            text("SELECT canonical_name FROM entities WHERE id = CAST(:id AS uuid)"),
            {"id": ids["athletes"][0]},
        ).scalar_one()
    assert name == "Athlete 1"


def test_ending_removes_the_staged_visibility(engine, owner_engine, coached):
    f, ids, _ = coached
    started = _start(engine, owner_engine, f, _manager(ids))
    row = _row(owner_engine, started.row.id)

    with _as_person(engine, f) as session:
        sessions.end(session, session.get(AccessViewSession, row.id))
        session.commit()
    _run(owner_engine)

    with Session(owner_engine) as session:
        staged = session.execute(
            text("SELECT count(*) FROM principal_visible_tuples WHERE principal_id = :id"),
            {"id": str(row.id)},
        ).scalar_one()
        with pytest.raises(sessions.SessionUnavailable) as caught:
            sessions.resolve(session, started.token, _admin(f))
    assert staged == 0
    assert caught.value.status_code == 410


def _shared_tuple(owner_engine, f, user_id: str) -> uuid.UUID:
    """A tuple only an item's sharing recipients hold, given to ``user_id``."""
    with Session(owner_engine) as session:
        dimension, key = uuid.uuid4(), uuid.uuid4()
        session.execute(
            text(
                "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                "VALUES (:d, :t, :p, 'scope', :k, 'Shared recipients')"
            ),
            {"d": dimension, "t": f.tenant, "p": f.project, "k": f"sharing_{dimension.hex}"},
        )
        session.execute(
            text(
                "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, name) "
                "VALUES (:k, :t, :p, :d, 'admitted', 'Shared recipient')"
            ),
            {"k": key, "t": f.tenant, "p": f.project, "d": dimension},
        )
        tuple_id = session.execute(
            text("SELECT lodge_intern_access_tuple(:p, CAST(:scopes AS jsonb), ARRAY[]::uuid[])"),
            {
                "p": f.project,
                "scopes": f'[{{"dimension_id": "{dimension}", "acceptable_keys": ["{key}"]}}]',
            },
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


def _staged(owner_engine, principal_id: str) -> set[uuid.UUID]:
    with Session(owner_engine) as session:
        return set(
            session.execute(
                text("SELECT tuple_id FROM principal_visible_tuples WHERE principal_id = :id"),
                {"id": principal_id},
            ).scalars()
        )


def test_real_person_is_viewed_under_the_session_id_with_their_own_rows(
    engine, owner_engine, coached
):
    f, ids, _ = coached
    shared = _shared_tuple(owner_engine, f, ids["theo"])

    started = _start(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))

    row = _row(owner_engine, started.row.id)
    assert row.status == "ready", row.error
    with Session(owner_engine) as session:
        viewed = viewed_principal(session, row)
        assert viewed is not None
        authz = resolve_project_authz(session, f.project, viewed.user)
        own = resolve_project_authz(session, f.project, ids["theo"])
    assert viewed.database == AccessPrincipal("user", str(row.id), viewer_project_id=row.project_id)
    # Nothing kept for Theo is found, yet the project answers as Theo.
    assert viewed.user.user_id == str(row.id)
    assert authz is not None and own is not None
    assert authz.role_ids == own.role_ids and authz.capabilities == own.capabilities
    with _viewing(engine, f, row, viewed.database) as session:
        assert _athletes(session, f) == {ids["athletes"][0]}
    staged = _staged(owner_engine, str(row.id))
    assert staged == _staged(owner_engine, ids["theo"]) - {shared}
    assert shared not in staged


def test_requests_are_audited_and_writes_and_exports_refused(engine, owner_engine, coached):
    f, ids, _ = coached
    started = _start(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))
    with tenant_scope(f.tenant):
        opening = _request("GET", f"/api/projects/{f.project}")
        row, _ = guard.open_session(started.token, _admin(f), opening)
        view = guard.admit(_request("GET", f"/api/projects/{f.project}", b"q=coach"), row)
        with pytest.raises(HTTPException) as write:
            guard.admit(_request("PATCH", f"/api/projects/{f.project}"), row)
        with pytest.raises(HTTPException) as export:
            guard.admit(_request("GET", f"/api/projects/{f.project}/export"), row)

    assert view.label == "Theo Harlan"
    assert write.value.status_code == 403
    assert write.value.detail == {
        "code": "view_as_read_only",
        "message": "You are viewing as Theo Harlan, so you cannot change anything.",
    }
    assert "export or download data" in export.value.detail["message"]
    with Session(owner_engine) as session:
        events = session.execute(
            text(
                "SELECT method, path, refused FROM access_view_events "
                "WHERE session_id=:s ORDER BY at"
            ),
            {"s": row.id},
        ).all()
    project = f"/api/projects/{f.project}"
    assert [tuple(event) for event in events] == [
        ("GET", f"{project}?q=coach", False),
        ("PATCH", project, True),
        ("GET", f"{project}/export", True),
    ]


def test_record_history_answers_while_viewing_as_someone(
    engine, owner_engine, coached, monkeypatch
):
    """The history route runs in the session's read-only transaction, as the viewed person."""
    from contextlib import nullcontext

    from backend.api.ontology import value_history

    f, ids, _ = coached
    started = _start(engine, owner_engine, f, Subject(kind="user", subject_id=ids["theo"]))
    row = _row(owner_engine, started.row.id)
    viewed = viewed_principal(Session(owner_engine), row)
    assert viewed is not None
    request = _request("POST", "/api/ontology/value-history/records")
    with _viewing(engine, f, row, viewed.database) as session:
        visible = session.scalars(
            text("SELECT id FROM entities WHERE project_id=:p"), {"p": f.project}
        ).all()
        assert visible
        monkeypatch.setattr(value_history, "get_session", lambda: nullcontext(session))
        answer = value_history.post_record_set_history(
            value_history.RecordSetHistoryRequest(entity_ids=[visible[0]]), request, viewed.user
        )
    assert answer["count_now"] >= 1


def test_refusal_admits_reads_and_reviewed_read_posts():
    assert guard.refusal(_request("GET", "/api/ontology/entities")) is None
    assert guard.refusal(_request("POST", "/api/ontology/entities/page")) is None
    # "Record history" in an app, and in Lodge, asks for its records in a body.
    for prefix in ("/api/ontology", "/api/public-apps/exapp_1"):
        for path in ("records", "records/batch"):
            history = f"{prefix}/value-history/{path}"
            assert guard.refusal(_request("POST", history)) is None
            assert guard.refusal(_request("DELETE", history)) == "change anything"
        # Right-clicking a total asks what it was worked out from, in a body too.
        breakdown = f"{prefix}/value-breakdown"
        assert guard.refusal(_request("POST", breakdown)) is None
        assert guard.refusal(_request("DELETE", breakdown)) == "change anything"
        assert guard.refusal(_request("POST", f"{prefix}/value-history")) == "change anything"
    assert guard.refusal(_request("POST", "/api/public-apps/a/b/value-history/records")) == (
        "change anything"
    )
    assert guard.refusal(_request("DELETE", "/api/ontology/entities/x")) == "change anything"
    assert guard.refusal(_request("GET", "/api/documents/x", b"download=1")) == (
        "export or download data"
    )


@pytest.mark.parametrize(
    "path",
    [
        # Opening an item in the Library records it as recent.
        "/api/projects/x/library/recents",
        # Opening a chat with the Library saves a conversation and its tabs.
        "/api/research/conversations",
        "/api/research/conversations/x/tabs",
        # Opening a table, document or video finds or creates its workspace.
        "/api/spreadsheet-workspaces",
        "/api/projects/x/document-workspaces/open-source/y",
        # Showing a spreadsheet or transform joins its collaboration session.
        "/api/realtime/sessions",
    ],
)
def test_opening_an_item_writes_that_a_view_stays_refused(path):
    """The client skips these while viewing as someone. They change things,
    so the guard keeps refusing them rather than treating an open as a read."""
    assert guard.refusal(_request("POST", path)) == "change anything"


def test_subjects_are_checked_before_anything_is_saved(engine, owner_engine, coached):
    f, ids, _ = coached
    bad = [
        Subject(kind="hypothetical_member"),
        Subject(kind="hypothetical_guest"),
        Subject(kind="user", subject_id=str(uuid.uuid4())),
        Subject(kind="user", subject_id=ids["theo"], entity_ids=(ids["coach"],)),
        _manager(ids, claims={"": "x"}),
        Subject(
            kind="hypothetical_member", role_id=ids["manager_role"], entity_ids=(uuid.uuid4(),)
        ),
    ]
    with _as_person(engine, f) as session:
        project = session.get(Project, f.project)
        for subject in bad:
            with pytest.raises(SubjectError):
                sessions.start(session, project, _admin(f), subject)
        session.rollback()
    with Session(owner_engine) as session:
        assert not session.execute(
            text("SELECT count(*) FROM access_view_sessions WHERE project_id=:p"),
            {"p": f.project},
        ).scalar_one()


def test_personas_compare_side_by_side(engine, owner_engine, coached):
    f, ids, _ = coached
    with _as_person(engine, f) as session:
        project = session.get(Project, f.project)
        theo = personas.create(
            session, project, _admin(f), "Theo", Subject(kind="user", subject_id=ids["theo"])
        )
        manager = personas.create(session, project, _admin(f), "New coach", _manager(ids))
        viewer = personas.create(
            session,
            project,
            _admin(f),
            "  Any   viewer ",
            Subject(kind="hypothetical_member", role_id=ids["viewer"]),
        )
        with pytest.raises(personas.PersonaConflict):
            personas.create(session, project, _admin(f), "Theo", _manager(ids))
        session.commit()
        listed = [
            personas.as_json(session, project, row)
            for row in personas.list_personas(session, project)
        ]
        persona_ids = [str(theo.id), str(manager.id), str(viewer.id)]
    assert [item["name"] for item in listed] == ["Any viewer", "New coach", "Theo"]

    with Session(owner_engine) as session:
        job = work.enqueue_job(
            session, f.project, "check_access", {"persona_ids": persona_ids}, None
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        result = work.get_job(session, f.project, job)
    assert result is not None and result["status"] == "succeeded", result
    compared = result["result"]
    athlete = next(g for g in compared["groups"] if g["entity_type"] == "athlete")["key"]
    counts = {p["name"]: p["groups"][athlete]["count"] for p in compared["personas"]}
    assert counts == {"Theo": 1, "New coach": 1, "Any viewer": 3}
    assert all(p["groups"][athlete]["total"] == 3 for p in compared["personas"])


def test_a_role_a_persona_uses_cannot_be_deleted(engine, owner_engine, coached):
    f, ids, _ = coached
    with _as_person(engine, f) as session:
        project = session.get(Project, f.project)
        before = grant_count(session, ids["manager_role"])
        personas.create(session, project, _admin(f), "New coach", _manager(ids))
        session.flush()
        assert grant_count(session, ids["manager_role"]) == before + 1
        with pytest.raises(RoleInUseError):
            delete_role(session, ids["manager_role"], tenant_id=f.tenant)


def _publish(owner_engine, f) -> uuid.UUID:
    with Session(owner_engine) as session:
        workspace = AppWorkspace(project_id=f.project, tenant_id=f.tenant, name="Team app")
        session.add(workspace)
        session.flush()
        publication = PublicAppPublication(
            project_id=f.project,
            tenant_id=f.tenant,
            app_workspace_id=workspace.id,
            token_hash=uuid.uuid4().hex * 2,
            token_nonce=uuid.uuid4().hex,
            display_name="Team app",
            revision=1,
            bundle_sha256="a" * 64,
        )
        session.add(publication)
        session.commit()
        return publication.id


def test_hypothetical_guest_reads_through_the_app_as_a_guest(engine, owner_engine, coached):
    f, ids, _ = coached
    app = _publish(owner_engine, f)
    subject = Subject(kind="hypothetical_guest", entity_ids=(ids["coach"],), publication_id=app)

    started = _start(engine, owner_engine, f, subject)

    row = _row(owner_engine, started.row.id)
    assert row.status == "ready", row.error
    assert row.label == "A guest linked to Coach T, in Team app"
    with Session(owner_engine) as session:
        viewed = viewed_principal(session, row)
    assert viewed is not None
    assert (viewed.database.kind, viewed.database.viewer_project_id) == ("guest", row.project_id)
    assert viewed.database.viewer_publication_id == row.publication_id
    assert viewed.user.granted_project_ids == [f.project]
    with _viewing(engine, f, row, viewed.database) as session:
        assert _athletes(session, f) == {ids["athletes"][0]}


@pytest.fixture
def invited(owner_engine, coached):
    """An invited guest of the coaching project, with no link yet."""
    f, ids, engine = coached
    email = f"invited-{uuid.uuid4().hex[:8]}@example.test"
    with Session(owner_engine) as session:
        guest = Guest(
            tenant_id=f.tenant,
            email=email,
            display_name="Lena",
            status="invited",
            created_via="invite",
        )
        session.add(guest)
        session.commit()
        guest_id = guest.id
    yield f, ids, engine, guest_id, email
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM principal_record_links WHERE principal_id=:g"), {"g": str(guest_id)}
        )
        connection.execute(text("DELETE FROM guests WHERE id=:g"), {"g": guest_id})


def _link(owner_engine, f, guest_id, entity_id, *, identifier: str, verified: bool) -> None:
    with Session(owner_engine) as session:
        session.add(
            PrincipalRecordLink(
                tenant_id=f.tenant,
                project_id=f.project,
                principal_kind="guest",
                principal_id=str(guest_id),
                entity_id=uuid.UUID(str(entity_id)),
                identifier_kind="email",
                identifier_value=identifier,
                status="verified" if verified else "pending",
                verified_by="staff" if verified else None,
                verified_at=utcnow() if verified else None,
            )
        )
        session.commit()


def _guest(guest_id, app) -> Subject:
    return Subject(kind="guest", subject_id=str(guest_id), publication_id=app)


@pytest.mark.parametrize("verified", [True, False])
def test_invited_guest_is_viewed_as_their_first_sign_in_leaves_them(
    engine, owner_engine, invited, verified
):
    """An attested link counts at once; a pending one naming their own email counts
    because signing in proves that mailbox."""
    f, ids, _, guest_id, email = invited
    app = _publish(owner_engine, f)
    _link(owner_engine, f, guest_id, ids["coach"], identifier=email, verified=verified)

    started = _start(engine, owner_engine, f, _guest(guest_id, app))

    row = _row(owner_engine, started.row.id)
    assert row.status == "ready", row.error
    assert row.label == "Lena (guest, not signed in yet), in Team app"
    with Session(owner_engine) as session:
        viewed = viewed_principal(session, row)
        listed = linked_guests(session, f.project, f.tenant)
    assert viewed is not None
    with _viewing(engine, f, row, viewed.database) as session:
        assert _athletes(session, f) == {ids["athletes"][0]}
        assert own_linked_entity_ids(session, f.project) == [uuid.UUID(str(ids["coach"]))]
    assert listed == [
        {"id": str(guest_id), "name": "Lena", "status": "invited", "records": ["Coach T"]}
    ]


def test_a_pending_link_naming_another_mailbox_does_not_count(engine, owner_engine, invited):
    f, ids, _, guest_id, _ = invited
    app = _publish(owner_engine, f)
    _link(owner_engine, f, guest_id, ids["coach"], identifier="other@example.test", verified=False)

    started = _start(engine, owner_engine, f, _guest(guest_id, app))

    row = _row(owner_engine, started.row.id)
    assert row.status == "ready", row.error
    with _viewing(engine, f, row, AccessPrincipal("guest", str(row.id))) as session:
        assert _athletes(session, f) == set()
        assert own_linked_entity_ids(session, f.project) == []
    with Session(owner_engine) as session:
        assert linked_guests(session, f.project, f.tenant) == []


def test_a_signed_in_guest_is_viewed_from_their_own_rows_not_projected(
    engine, owner_engine, invited
):
    """Once active, a guest's view is what the access engine wrote for them, so a
    pending link that their next sign-in would verify is not counted early."""
    f, ids, _, guest_id, email = invited
    app = _publish(owner_engine, f)
    _link(owner_engine, f, guest_id, ids["coach"], identifier=email, verified=False)
    with owner_engine.begin() as connection:
        connection.execute(text("UPDATE guests SET status='active' WHERE id=:g"), {"g": guest_id})

    started = _start(engine, owner_engine, f, _guest(guest_id, app))

    row = _row(owner_engine, started.row.id)
    assert row.status == "ready", row.error
    assert row.label == "Lena (guest), in Team app"
    with _viewing(engine, f, row, AccessPrincipal("guest", str(row.id))) as session:
        assert _athletes(session, f) == set()
    with Session(owner_engine) as session:
        assert linked_guests(session, f.project, f.tenant) == []


def test_an_invited_guest_persona_is_compared_as_their_first_sign_in(engine, owner_engine, invited):
    f, ids, _, guest_id, email = invited
    app = _publish(owner_engine, f)
    _link(owner_engine, f, guest_id, ids["coach"], identifier=email, verified=True)
    with _as_person(engine, f) as session:
        project = session.get(Project, f.project)
        persona = personas.create(
            session, project, _admin(f), "Lena in the app", _guest(guest_id, app)
        )
        session.commit()
        persona_id = str(persona.id)

    with Session(owner_engine) as session:
        job = work.enqueue_job(
            session, f.project, "check_access", {"persona_ids": [persona_id]}, None
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        result = work.get_job(session, f.project, job)
    assert result is not None and result["status"] == "succeeded", result
    compared = result["result"]
    athlete = next(g for g in compared["groups"] if g["entity_type"] == "athlete")["key"]
    assert [p["groups"][athlete]["count"] for p in compared["personas"]] == [1]
