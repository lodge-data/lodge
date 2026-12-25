"""Asking a teammate to put a source on their own login, and their answer."""

from datetime import datetime, timezone

import pytest
from sqlmodel import select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.audit.logs import AuditLog
from backend.models.base import utcnow
from backend.models.communications.notifications import Notification
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.login_requests import ConnectorLoginRequest
from backend.models.project_branches import ProjectBranch
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.notifications.dispatch import OWNER_ONLY_VERBS
from backend.modules.notifications.email import _format_row
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.conftest import _token_for
from backend.tests.support.http_fixtures import _create_user

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

REPOS = {"repos": ["example/one", "example/two"]}


def _as(user) -> dict:
    return {"Authorization": f"Bearer {_token_for(user)}"}


def _login(db_session, project, owner, *, repos=REPOS, actions=("read",), audience="projects"):
    row = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=owner.id,
        connector_type="github",
        display_name=f"{owner.display_name}'s GitHub",
        credentials_encrypted=encrypt_credentials({"personal_access_token": "test-only"}),
        resource_config=repos,
        audience=audience,
        project_ids=[str(project.id)] if audience == "projects" else [],
        allowed_actions=list(actions),
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _member(db_session, project, user, role="editor"):
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(db_session, key=role, tenant_id=None),
        )
    )
    db_session.commit()


@pytest.fixture
def asker(db_session, project):
    user = _create_user(db_session, email="asker@test.local")
    user.tenant_id = project.tenant_id
    db_session.add(user)
    db_session.commit()
    _member(db_session, project, user)
    return user


@pytest.fixture
def teammate(db_session, project, normal_user):
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.commit()
    _member(db_session, project, normal_user)
    return normal_user


def _source(client, db_session, project, account, *, name="Issues"):
    created = client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "github",
            "display_name": name,
            "account_id": str(account.id),
            "config": {"repos": ["example/one"]},
        },
    )
    assert created.status_code == 200, created.text
    return db_session.get(ConnectorConfig, created.json()["id"])


@pytest.fixture
def sources(admin_client, db_session, project, admin_user):
    mine = _login(db_session, project, admin_user)
    return [
        _source(admin_client, db_session, project, mine, name="Issues"),
        _source(admin_client, db_session, project, mine, name="Roadmap"),
    ]


def _ask(client, user, project, recipient, connectors):
    return client.post(
        "/api/connectors/login-requests",
        json={
            "project_id": str(project.id),
            "recipient_user_id": str(recipient.id),
            "connector_ids": [str(item.id) for item in connectors],
        },
        headers=_as(user),
    )


def _open(client, user, project):
    response = client.get(
        f"/api/connectors/login-requests?project_id={project.id}", headers=_as(user)
    )
    assert response.status_code == 200, response.text
    return response.json()


def _fulfill(client, user, request_id, account, **extra):
    return client.post(
        f"/api/connectors/login-requests/{request_id}/fulfill",
        json={"account_id": str(account.id), **extra},
        headers=_as(user),
    )


def test_teammate_answers_one_ask_for_several_sources_with_their_login(
    client, db_session, project, sources, asker, teammate
):
    sent = _ask(client, asker, project, teammate, sources)
    assert sent.status_code == 200, sent.text

    notes = db_session.exec(
        select(Notification).where(
            Notification.user_id == teammate.id,
            Notification.verb == "connector.login.requested",
        )
    ).all()
    assert sorted(note.delivery for note in notes) == ["email", "in_app"]
    assert [item["name"] for item in notes[0].payload["sources"]] == ["Issues", "Roadmap"]

    incoming = _open(client, teammate, project)["incoming"]
    assert [item["connector_name"] for item in incoming] == ["Issues", "Roadmap"]
    assert incoming[0]["requested_by"]["name"] == "asker"
    assert incoming[0]["needs"] == {"allowed_actions": ["read"], "background": False}
    assert [item["recipient"]["name"] for item in _open(client, asker, project)["outgoing"]] == [
        "user",
        "user",
    ]

    own = _login(db_session, project, teammate)
    for item in incoming:
        answered = _fulfill(client, teammate, item["id"], own)
        assert answered.status_code == 200, answered.text

    db_session.expire_all()
    for source in sources:
        assert db_session.get(ConnectorConfig, source.id).account_id == own.id
        assert db_session.get(ConnectorConfig, source.id).config_json == {"repos": ["example/one"]}
    rows = db_session.exec(select(ConnectorLoginRequest)).all()
    assert {row.status for row in rows} == {"fulfilled"}
    audit = db_session.exec(
        select(AuditLog).where(
            AuditLog.event_type == "connector.account.switched",
            AuditLog.target_id == str(sources[0].id),
        )
    ).one()
    assert audit.details["requested_by_user_id"] == str(asker.id)
    assert audit.details["to_account_id"] == str(own.id)
    in_app = next(note for note in notes if note.delivery == "in_app")
    db_session.refresh(in_app)
    assert in_app.read_at is not None
    told = db_session.exec(
        select(Notification).where(
            Notification.user_id == asker.id,
            Notification.verb == "connector.login.request_resolved",
        )
    ).all()
    assert sorted(note.payload["name"] for note in told) == ["Issues", "Roadmap"]
    assert {note.payload["outcome"] for note in told} == {"fulfilled"}
    assert _open(client, teammate, project) == {"incoming": [], "outgoing": [], "can_ask": True}


def test_requests_never_reach_subscribers():
    assert "connector.login.requested" in OWNER_ONLY_VERBS
    assert "connector.login.request_resolved" in OWNER_ONLY_VERBS


def test_teammate_must_answer_with_their_own_login(
    client, db_session, project, sources, asker, teammate, admin_user
):
    _ask(client, asker, project, teammate, sources[:1])
    request_id = _open(client, teammate, project)["incoming"][0]["id"]
    someone_elses = _login(db_session, project, admin_user)
    assert _fulfill(client, teammate, request_id, someone_elses).status_code == 403


def test_only_the_teammate_asked_can_answer(client, db_session, project, sources, asker, teammate):
    _ask(client, asker, project, teammate, sources[:1])
    request_id = _open(client, teammate, project)["incoming"][0]["id"]
    asker_login = _login(db_session, project, asker)
    assert _fulfill(client, asker, request_id, asker_login).status_code == 404
    declined = client.post(
        f"/api/connectors/login-requests/{request_id}/decline", headers=_as(asker)
    )
    assert declined.status_code == 404


def test_a_viewer_cannot_ask(client, db_session, project, sources, teammate):
    viewer = _create_user(db_session, email="viewer@test.local")
    viewer.tenant_id = project.tenant_id
    db_session.add(viewer)
    db_session.commit()
    _member(db_session, project, viewer, role="viewer")
    assert _ask(client, viewer, project, teammate, sources[:1]).status_code == 404
    teammates = client.get(
        f"/api/connectors/login-requests/teammates?project_id={project.id}", headers=_as(viewer)
    )
    assert teammates.status_code == 404


def test_only_people_in_the_project_can_be_asked(client, db_session, project, sources, asker):
    outsider = _create_user(db_session, email="outsider@test.local")
    assert _ask(client, asker, project, outsider, sources[:1]).status_code == 404
    listed = client.get(
        f"/api/connectors/login-requests/teammates?project_id={project.id}", headers=_as(asker)
    )
    assert listed.status_code == 200, listed.text
    names = [row["name"] for row in listed.json()]
    assert "outsider" not in names and "asker" not in names


def test_asking_for_a_source_already_on_their_login_is_refused(
    client, db_session, project, asker, teammate, admin_client
):
    theirs = _login(db_session, project, teammate)
    source = _source(admin_client, db_session, project, theirs)
    response = _ask(client, asker, project, teammate, [source])
    assert response.status_code == 409
    assert "already uses" in response.json()["detail"]


def test_asking_again_replaces_the_open_ask(client, db_session, project, sources, asker, teammate):
    other = _create_user(db_session, email="other@test.local")
    other.tenant_id = project.tenant_id
    db_session.add(other)
    db_session.commit()
    _member(db_session, project, other)
    _ask(client, asker, project, teammate, sources[:1])
    again = _ask(client, asker, project, other, sources[:1])
    assert again.status_code == 200, again.text
    rows = db_session.exec(
        select(ConnectorLoginRequest).order_by(ConnectorLoginRequest.created_at)
    ).all()
    assert [row.status for row in rows] == ["cancelled", "pending"]
    assert _open(client, teammate, project)["incoming"] == []


def test_decline_tells_the_asker(client, db_session, project, sources, asker, teammate):
    _ask(client, asker, project, teammate, sources[:1])
    request_id = _open(client, teammate, project)["incoming"][0]["id"]
    declined = client.post(
        f"/api/connectors/login-requests/{request_id}/decline", headers=_as(teammate)
    )
    assert declined.status_code == 200, declined.text
    note = db_session.exec(
        select(Notification).where(
            Notification.user_id == asker.id,
            Notification.verb == "connector.login.request_resolved",
        )
    ).one()
    assert note.payload["outcome"] == "declined"
    assert note.payload["name"] == "Issues"
    again = client.post(
        f"/api/connectors/login-requests/{request_id}/decline", headers=_as(teammate)
    )
    assert again.status_code == 409


def test_an_editor_can_withdraw_an_ask(client, db_session, project, sources, asker, teammate):
    _ask(client, asker, project, teammate, sources[:1])
    request_id = _open(client, teammate, project)["incoming"][0]["id"]
    cancelled = client.post(
        f"/api/connectors/login-requests/{request_id}/cancel", headers=_as(asker)
    )
    assert cancelled.status_code == 200, cancelled.text
    assert _open(client, teammate, project)["incoming"] == []
    own = _login(db_session, project, teammate)
    assert _fulfill(client, teammate, request_id, own).status_code == 409


def test_an_ask_lapses_when_the_asker_loses_edit_access(
    client, db_session, project, sources, asker, teammate
):
    _ask(client, asker, project, teammate, sources[:1])
    request_id = _open(client, teammate, project)["incoming"][0]["id"]
    membership = db_session.exec(
        select(ProjectMember).where(ProjectMember.user_id == asker.id)
    ).one()
    db_session.delete(membership)
    db_session.commit()
    own = _login(db_session, project, teammate)
    response = _fulfill(client, teammate, request_id, own)
    assert response.status_code == 409
    db_session.expire_all()
    assert db_session.get(ConnectorConfig, sources[0].id).account_id != own.id


def test_a_login_that_cannot_reach_the_source_is_refused(
    client, db_session, project, sources, asker, teammate
):
    _ask(client, asker, project, teammate, sources[:1])
    request_id = _open(client, teammate, project)["incoming"][0]["id"]
    narrower = _login(db_session, project, teammate, repos={"repos": ["example/two"]})
    assert _fulfill(client, teammate, request_id, narrower).status_code == 403
    db_session.expire_all()
    assert db_session.get(ConnectorLoginRequest, request_id).status == "pending"


def test_a_login_that_can_do_less_needs_the_teammates_confirmation(
    client, admin_client, db_session, project, admin_user, asker, teammate
):
    writer = _login(db_session, project, admin_user, actions=("read", "github.Issue.create"))
    source = _source(admin_client, db_session, project, writer)
    _ask(client, asker, project, teammate, [source])
    incoming = _open(client, teammate, project)["incoming"][0]
    assert incoming["needs"]["allowed_actions"] == ["read", "github.Issue.create"]
    reader = _login(db_session, project, teammate)
    # The request never offers a login that would cost the source something.
    assert _open(client, teammate, project)["incoming"][0]["logins"] == []
    held = _fulfill(client, teammate, incoming["id"], reader)
    assert held.status_code == 409
    assert held.json()["detail"] == {
        "reason": "reduced_access",
        "lost": ["action:github.Issue.create"],
    }
    accepted = _fulfill(client, teammate, incoming["id"], reader, accept_reduced_access=True)
    assert accepted.status_code == 200, accepted.text
    told = db_session.exec(
        select(Notification).where(
            Notification.user_id == asker.id,
            Notification.verb == "connector.login.request_resolved",
        )
    ).one()
    assert told.payload["lost"] == ["action:github.Issue.create"]


def test_a_branch_of_another_project_never_receives_the_switch(
    client, db_session, project, sources, asker, teammate, admin_user
):
    other = Project(tenant_id=project.tenant_id, name="Other", owner_id=admin_user.id)
    db_session.add(other)
    db_session.flush()
    foreign = ProjectBranch(
        tenant_id=project.tenant_id, project_id=other.id, name="Elsewhere", clock_at=utcnow()
    )
    db_session.add(foreign)
    db_session.commit()
    sent = _ask(client, asker, project, teammate, sources[:1])
    assert sent.status_code == 200, sent.text
    own = _login(db_session, project, teammate)
    answered = client.post(
        f"/api/connectors/login-requests/{sent.json()['request_ids'][0]}/fulfill",
        json={"account_id": str(own.id)},
        headers={**_as(teammate), "X-Lodge-Branch-Id": str(foreign.id)},
    )
    assert answered.status_code == 200, answered.text
    db_session.expire_all()
    assert db_session.get(ConnectorConfig, sources[0].id).account_id == own.id
    forked = db_session.exec(
        select(ConnectorConfig)
        .where(ConnectorConfig.project_branch_id == foreign.id)
        .execution_options(include_all_project_branches=True)
    ).all()
    assert forked == []


def test_a_login_signed_in_from_the_request_answers_it(
    client, db_session, project, sources, asker, teammate
):
    _ask(client, asker, project, teammate, sources)
    incoming = _open(client, teammate, project)["incoming"]
    # Signing in from the card leaves the login waiting for a source to use it.
    signed_in = _login(db_session, project, teammate)
    signed_in.status = "configuring"
    db_session.add(signed_in)
    db_session.commit()

    for item in incoming:
        answered = _fulfill(client, teammate, item["id"], signed_in)
        assert answered.status_code == 200, answered.text

    db_session.expire_all()
    assert db_session.get(ConnectorAccount, signed_in.id).status == "active"
    for source in sources:
        assert db_session.get(ConnectorConfig, source.id).account_id == signed_in.id


def test_a_refused_answer_leaves_a_just_signed_in_login_waiting(
    client, db_session, project, sources, asker, teammate
):
    _ask(client, asker, project, teammate, sources[:1])
    request_id = _open(client, teammate, project)["incoming"][0]["id"]
    narrower = _login(db_session, project, teammate, repos={"repos": ["example/two"]})
    narrower.status = "configuring"
    db_session.add(narrower)
    db_session.commit()

    assert _fulfill(client, teammate, request_id, narrower).status_code == 403

    db_session.expire_all()
    assert db_session.get(ConnectorAccount, narrower.id).status == "configuring"
    assert db_session.get(ConnectorLoginRequest, request_id).status == "pending"


def test_the_request_offers_only_logins_that_will_work(
    client, db_session, project, sources, asker, teammate, admin_user
):
    _ask(client, asker, project, teammate, sources)
    other = Project(tenant_id=project.tenant_id, name="Other", owner_id=admin_user.id)
    db_session.add(other)
    db_session.commit()
    older = _login(db_session, project, teammate)
    newer = _login(db_session, project, teammate)
    older.created_at = datetime(2026, 11, 2, tzinfo=timezone.utc)
    newer.created_at = datetime(2026, 11, 11, tzinfo=timezone.utc)
    _login(db_session, project, teammate, repos={"repos": ["example/two"]})
    not_shared_here = _login(db_session, project, teammate)
    not_shared_here.project_ids = [str(other.id)]
    waiting = _login(db_session, project, teammate)
    waiting.status = "configuring"
    db_session.add_all([older, newer, not_shared_here, waiting])
    db_session.commit()

    incoming = _open(client, teammate, project)["incoming"]

    for item in incoming:
        assert [login["id"] for login in item["logins"]] == [str(newer.id), str(older.id)]
        assert item["logins"][0]["display_name"] == "user's GitHub"


def test_only_people_who_can_sign_in_for_the_project_can_be_asked(
    client, db_session, project, sources, asker
):
    viewer = _create_user(db_session, email="viewer@test.local")
    viewer.tenant_id = project.tenant_id
    db_session.add(viewer)
    db_session.commit()
    _member(db_session, project, viewer, role="viewer")

    listed = client.get(
        f"/api/connectors/login-requests/teammates?project_id={project.id}", headers=_as(asker)
    )
    asked = _ask(client, asker, project, viewer, sources[:1])

    assert listed.status_code == 200, listed.text
    assert "viewer" not in [row["name"] for row in listed.json()]
    assert asked.status_code == 404


def test_the_email_digest_names_who_asked_on_one_line():
    row = Notification(
        verb="connector.login.requested",
        payload={
            "requested_by_name": "Mark",
            "sources": [{"name": "Board\ndecks"}, {"name": "Hiring"}],
        },
    )
    assert _format_row(row) == (
        "Mark asked you to sign in for Board decks, Hiring. "
        "Open Connections in the project to answer."
    )
