"""Replacing a saved key with one for another account waits for its author to confirm.

The existing credential editors save through the shared save path, which
refuses a change of account with 409 ``login_identity_changed`` and holds the
new credentials server-side. The switch-identity routes apply them once, for
the same person, without the secret crossing the browser again.
"""

import httpx
import pytest
from sqlmodel import select

from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.models.audit.logs import AuditLog
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.project_branches import ProjectBranch

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

OLD = {"account_sid": "AC" + "1" * 32, "auth_token": "old-token"}
NEW = {"account_sid": "AC" + "2" * 32, "auth_token": "new-token"}


@pytest.fixture(autouse=True)
def provider_answers(mock_httpx):
    # The editors test a connection after saving it; the provider says yes.
    mock_httpx.route().mock(return_value=httpx.Response(200, json={}))


@pytest.fixture
def held_key(db_session, project):
    """A Twilio connection that holds its own key."""
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="twilio",
        display_name="Texts",
        credentials_encrypted=encrypt_credentials(OLD),
        config_json={"sender": "+15555550100"},
        status="active",
    )
    db_session.add(connector)
    db_session.commit()
    return connector


@pytest.fixture
def login(db_session, project, admin_user):
    """A Twilio login with a connection bound to it."""
    from backend.core.connectors.security.grants import bind_account

    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="twilio",
        display_name="Texts login",
        audience="projects",
        project_ids=[str(project.id)],
        credentials_encrypted=encrypt_credentials(OLD),
        status="active",
    )
    db_session.add(account)
    db_session.flush()
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="twilio",
        display_name="Texts",
        credentials_encrypted="",
        config_json={"sender": "+15555550100"},
        status="active",
    )
    bind_account(connector, account)
    db_session.add(connector)
    db_session.commit()
    return account, connector


def _refused(response, target):
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["reason"] == "login_identity_changed"
    assert (detail["target_kind"], detail["target_id"]) == target
    assert detail["connector_type"] == "twilio"
    assert detail["message"] == (
        f"This key is for Twilio account {NEW['account_sid']}, but this login is "
        f"Twilio account {OLD['account_sid']}. Lodge did not change anything."
    )
    assert detail["old_identity"] == f"Twilio account {OLD['account_sid']}"
    assert detail["new_identity"] == f"Twilio account {NEW['account_sid']}"
    assert detail["pending_id"]
    return detail["pending_id"]


def _saved(db_session, row):
    db_session.refresh(row)
    return decrypt_credentials(row.credentials_encrypted)


def test_key_for_another_account_is_held_until_its_author_confirms(
    admin_client, db_session, held_key
):
    pending = _refused(
        admin_client.post(f"/api/connectors/{held_key.id}/credentials", json={"credentials": NEW}),
        ("connector", str(held_key.id)),
    )
    assert _saved(db_session, held_key) == OLD

    confirmed = admin_client.post(
        f"/api/connectors/{held_key.id}/switch-identity", json={"pending_id": pending}
    )

    assert confirmed.status_code == 200, confirmed.text
    assert _saved(db_session, held_key) == NEW
    assert held_key.provider_login == f"Twilio account {NEW['account_sid']}"
    assert held_key.previous_provider_login == f"Twilio account {OLD['account_sid']}"
    assert db_session.exec(
        select(AuditLog).where(AuditLog.event_type == "connector.credentials.identity_switched")
    ).one()
    again = admin_client.post(
        f"/api/connectors/{held_key.id}/switch-identity", json={"pending_id": pending}
    )
    assert again.status_code == 404


def test_new_secret_for_the_same_account_saves_at_once(admin_client, db_session, held_key):
    same = {**OLD, "auth_token": "rotated"}

    response = admin_client.post(
        f"/api/connectors/{held_key.id}/credentials", json={"credentials": same}
    )

    assert response.status_code == 200, response.text
    assert _saved(db_session, held_key) == same


def test_login_key_for_another_account_is_held_until_its_owner_confirms(
    admin_client, db_session, project, login
):
    account, connector = login
    pending = _refused(
        admin_client.post(f"/api/connectors/{connector.id}/credentials", json={"credentials": NEW}),
        ("account", str(account.id)),
    )
    assert _saved(db_session, account) == OLD

    confirmed = admin_client.post(
        f"/api/connectors/accounts/{account.id}/switch-identity",
        json={"pending_id": pending, "project_id": str(project.id)},
    )

    assert confirmed.status_code == 200, confirmed.text
    assert _saved(db_session, account) == NEW
    assert account.previous_provider_login == f"Twilio account {OLD['account_sid']}"


def test_someone_else_cannot_claim_a_held_change(
    client, db_session, project, held_key, admin_user, normal_user
):
    from backend.models.projects.members import ProjectMember
    from backend.modules.permissions.role_lookup import role_id_for_key
    from backend.tests.support.http_fixtures import _token_for

    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
        )
    )
    db_session.commit()
    pending = _refused(
        client.post(
            f"/api/connectors/{held_key.id}/credentials",
            json={"credentials": NEW},
            headers={"Authorization": f"Bearer {_token_for(admin_user)}"},
        ),
        ("connector", str(held_key.id)),
    )

    stolen = client.post(
        f"/api/connectors/{held_key.id}/switch-identity",
        json={"pending_id": pending},
        headers={"Authorization": f"Bearer {_token_for(normal_user)}"},
    )

    assert stolen.status_code == 404
    assert _saved(db_session, held_key) == OLD


def test_confirming_inside_a_branch_changes_only_the_branchs_copy(
    admin_client, db_session, project, held_key
):
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="new account")
    db_session.add(branch)
    db_session.commit()
    pending = _refused(
        admin_client.post(f"/api/connectors/{held_key.id}/credentials", json={"credentials": NEW}),
        ("connector", str(held_key.id)),
    )

    confirmed = admin_client.post(
        f"/api/connectors/{held_key.id}/switch-identity",
        json={"pending_id": pending},
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )

    assert confirmed.status_code == 200, confirmed.text
    rows = {
        row.project_branch_id: decrypt_credentials(row.credentials_encrypted)
        for row in db_session.exec(
            select(ConnectorConfig)
            .where(ConnectorConfig.project_id == project.id)
            .execution_options(include_all_project_branches=True, populate_existing=True)
        )
    }
    assert rows[None]["account_sid"] == OLD["account_sid"]
    assert rows[branch.id]["account_sid"] == NEW["account_sid"]


@pytest.mark.parametrize("already_copied", [False, True])
def test_a_change_started_inside_a_branch_can_be_confirmed_there(
    admin_client, db_session, project, held_key, already_copied
):
    """The refusal rolls back the branch copy it was judged on, so the held
    change has to name the connection, not that copy."""
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="new account")
    db_session.add(branch)
    db_session.commit()
    headers = {"X-Lodge-Branch-Id": str(branch.id)}
    url = f"/api/connectors/{held_key.id}"
    if already_copied:
        same = {**OLD, "auth_token": "rotated"}
        saved = admin_client.post(f"{url}/credentials", json={"credentials": same}, headers=headers)
        assert saved.status_code == 200, saved.text

    pending = _refused(
        admin_client.post(f"{url}/credentials", json={"credentials": NEW}, headers=headers),
        ("connector", str(held_key.id)),
    )
    confirmed = admin_client.post(
        f"{url}/switch-identity", json={"pending_id": pending}, headers=headers
    )

    assert confirmed.status_code == 200, confirmed.text
    rows = {
        row.project_branch_id: decrypt_credentials(row.credentials_encrypted)
        for row in db_session.exec(
            select(ConnectorConfig)
            .where(ConnectorConfig.project_id == project.id)
            .execution_options(include_all_project_branches=True, populate_existing=True)
        )
    }
    assert rows == {None: OLD, branch.id: NEW}
