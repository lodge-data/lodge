"""Switching whose login a source uses keeps its setup and never widens access."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.ontology.branch_scope import selected_branch_scope, visible_scoped_row_or_none
from backend.models.audit.logs import AuditLog
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.project_branches import ProjectBranch
from backend.models.projects.members import ProjectMember
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.conftest import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

REPOS = {"repos": ["example/one", "example/two"]}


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


def _member(db_session, project, user, role="admin"):
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(db_session, key=role, tenant_id=None),
        )
    )
    db_session.commit()


@pytest.fixture
def source(admin_client, db_session, project, admin_user):
    jordan = _login(db_session, project, admin_user)
    created = admin_client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "github",
            "display_name": "Issues",
            "account_id": str(jordan.id),
            "config": {"repos": ["example/one"]},
        },
    )
    assert created.status_code == 200, created.text
    connector = db_session.get(ConnectorConfig, created.json()["id"])
    connector.status = "error"
    connector.consecutive_failures = 4
    db_session.add(connector)
    db_session.commit()
    return connector


def _switch(client, connector, account, **extra):
    return client.post(
        f"/api/connectors/{connector.id}/account",
        json={"account_id": str(account.id), **extra},
    )


def test_teammate_moves_a_source_onto_their_own_login_keeping_its_setup(
    client, db_session, project, source, normal_user
):
    _member(db_session, project, normal_user)
    alexa = _login(db_session, project, normal_user)
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})

    response = _switch(client, source, alexa)

    assert response.status_code == 200, response.text
    db_session.refresh(source)
    assert source.account_id == alexa.id
    assert source.config_json == {"repos": ["example/one"]}
    assert source.display_name == "Issues"
    assert source.status == "active" and source.consecutive_failures == 0
    event = db_session.exec(
        select(AuditLog).where(
            AuditLog.event_type == "connector.account.switched",
            AuditLog.target_id == str(source.id),
        )
    ).one()
    assert event.details["to_account_id"] == str(alexa.id)


def test_switching_a_login_inside_a_branch_changes_only_the_branch_copy(
    admin_client, db_session, project, source, admin_user
):
    main_account_id = source.account_id
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    replacement = _login(db_session, project, admin_user)

    response = admin_client.post(
        f"/api/connectors/{source.id}/account",
        json={"account_id": str(replacement.id)},
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["connector_id"] == str(source.id)
    db_session.expire_all()
    main = db_session.get(ConnectorConfig, source.id)
    assert main.account_id == main_account_id
    assert main.status == "error"
    with selected_branch_scope(branch.id):
        working = visible_scoped_row_or_none(db_session, ConnectorConfig, source.id)
    assert working is not None and working.id != source.id
    assert working.project_branch_id == branch.id
    assert working.account_id == replacement.id
    assert working.config_json == {"repos": ["example/one"]}
    assert working.status == "active" and working.consecutive_failures == 0


def test_a_login_that_cannot_reach_the_source_is_refused(
    admin_client, db_session, project, source, admin_user
):
    narrower = _login(db_session, project, admin_user, repos={"repos": ["example/two"]})
    response = _switch(admin_client, source, narrower)
    assert response.status_code == 403, response.text
    db_session.refresh(source)
    assert source.account_id != narrower.id


def test_a_login_that_can_do_less_needs_confirmation(admin_client, db_session, project, admin_user):
    writer = _login(db_session, project, admin_user, actions=("read", "github.Issue.create"))
    created = admin_client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "github",
            "display_name": "Issues",
            "account_id": str(writer.id),
            "config": {"repos": ["example/one"]},
        },
    )
    assert created.status_code == 200, created.text
    connector = db_session.get(ConnectorConfig, created.json()["id"])
    reader = _login(db_session, project, admin_user)

    held = _switch(admin_client, connector, reader)
    assert held.status_code == 409, held.text
    assert held.json()["detail"] == {
        "reason": "reduced_access",
        "lost": ["action:github.Issue.create"],
    }
    accepted = _switch(admin_client, connector, reader, accept_reduced_access=True)
    assert accepted.status_code == 200, accepted.text


def test_nobody_can_borrow_someone_elses_personal_login(
    client, db_session, project, source, admin_user, normal_user
):
    _member(db_session, project, normal_user)
    private = _login(db_session, project, admin_user, audience="personal")
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})
    response = _switch(client, source, private)
    assert response.status_code in (403, 404), response.text


def test_a_viewer_cannot_switch_logins(client, db_session, project, source, normal_user):
    _member(db_session, project, normal_user, role="viewer")
    own = _login(db_session, project, normal_user)
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})
    assert _switch(client, source, own).status_code == 404


def test_a_pasted_key_cannot_claim_to_be_a_provider_sign_in(admin_client, db_session, project):
    created = admin_client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "slack",
            "display_name": "Ops Slack",
            "config": {"workspace_id": "T0ABC", "channel_ids": ["C0ABC"]},
            "credentials": {
                "access_token": "xoxb-pasted",
                "__lodge_provider_sign_in": True,
            },
        },
    )
    assert created.status_code == 200, created.text
    status = admin_client.get(f"/api/connectors/{created.json()['id']}/credentials")
    assert status.status_code == 200, status.text
    assert status.json()["sign_in"] == "fields"
