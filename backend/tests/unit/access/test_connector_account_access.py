"""Credential release, resource confinement, and revocation contracts."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.core.connectors.security.accounts import (
    enforce_resource_config,
    load_connector_credentials,
)
from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.models.access.users import User
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tenants.tenants import Tenant


@pytest.fixture
def connection(monkeypatch):
    monkeypatch.setattr(
        "backend.core.auth.project_access.verify_project_access", lambda *args, **kwargs: None
    )
    owner = User(id=uuid.uuid4(), email="owner@example.test", display_name="Owner")
    account = ConnectorAccount(
        owner_user_id=owner.id,
        connector_type="github",
        display_name="Repository",
        credentials_encrypted=encrypt_credentials({"personal_access_token": "private-token"}),
        resource_config={"repos": ["acme/one", "acme/two"]},
    )
    binding = ConnectorConfig(
        project_id=uuid.uuid4(),
        connector_type="github",
        display_name="Repository",
        account_id=account.id,
        config_json={"repos": ["acme/one"]},
        credentials_encrypted=encrypt_credentials({"__lodge_account_id": str(account.id)}),
    )
    rows = {(User, owner.id): owner, (ConnectorAccount, account.id): account}
    session = SimpleNamespace(get=lambda model, key: rows.get((model, key)))
    return session, owner, account, binding, rows


def test_owner_can_use_personal_account(connection):
    session, owner, _, binding, _ = connection
    result = load_connector_credentials(session, binding, actor_id=owner.id)
    assert result["personal_access_token"] == "private-token"


@pytest.mark.parametrize("actor", [None, "other-user"])
def test_personal_credentials_are_not_released_to_other_callers(connection, actor):
    session, _, _, binding, _ = connection
    with pytest.raises(HTTPException) as error:
        load_connector_credentials(session, binding, actor_id=actor)
    assert error.value.status_code == 403


def test_direct_decryption_cannot_bypass_account_grants(connection):
    _, _, _, binding, _ = connection
    with pytest.raises(ValueError, match="access check"):
        decrypt_credentials(binding.credentials_encrypted)


@pytest.mark.parametrize(
    "config",
    [
        {"repos": []},
        {},
        {"repos": ["acme/three"]},
        {"repos": ["acme/one"], "api_base_url": "https://elsewhere.test"},
    ],
)
def test_resource_scope_cannot_be_widened_or_redirected(connection, config):
    _, _, account, _, _ = connection
    with pytest.raises(HTTPException):
        enforce_resource_config(account, config)


def test_nonempty_resource_subset_and_timeout_are_allowed(connection):
    _, _, account, _, _ = connection
    enforce_resource_config(account, {"repos": ["acme/two"], "request_timeout_seconds": 10})


@pytest.mark.parametrize(
    "change", ["revoked", "owner_deleted", "owner_inactive", "wrong_tenant", "wrong_provider"]
)
def test_credential_release_rechecks_live_account_state(connection, change):
    session, owner, account, binding, rows = connection
    if change == "revoked":
        account.status = "revoked"
    elif change == "owner_deleted":
        rows.pop((User, owner.id))
    elif change == "owner_inactive":
        owner.is_active = False
    elif change == "wrong_tenant":
        account.tenant_id = uuid.uuid4()
    else:
        account.connector_type = "gmail"
    with pytest.raises(HTTPException):
        load_connector_credentials(session, binding, actor_id=owner.id)


def test_read_grant_does_not_authorize_write(connection):
    session, owner, _, binding, _ = connection
    with pytest.raises(HTTPException):
        load_connector_credentials(session, binding, actor_id=owner.id, action="gmail.send")


def test_project_sharing_is_an_explicit_allowlist(connection):
    session, _, account, binding, rows = connection
    actor = User(id=uuid.uuid4(), email="actor@example.test", display_name="Actor")
    rows[(User, actor.id)] = actor
    account.audience = "projects"
    account.project_ids = [str(binding.project_id)]
    load_connector_credentials(session, binding, actor_id=actor.id)
    binding.project_id = uuid.uuid4()
    with pytest.raises(HTTPException):
        load_connector_credentials(session, binding, actor_id=actor.id)


def test_unattended_use_requires_separate_permission(connection):
    session, _, account, binding, _ = connection
    account.audience = "projects"
    account.project_ids = [str(binding.project_id)]
    with pytest.raises(HTTPException):
        load_connector_credentials(session, binding, background=True)
    account.background_enabled = True
    load_connector_credentials(session, binding, background=True)


def test_the_owners_own_scheduled_work_uses_a_personal_login_unattended(connection):
    # A pipeline its owner owns runs as them on a schedule; the login is theirs.
    session, owner, account, binding, _ = connection
    assert account.audience == "personal"
    assert account.background_enabled is False

    result = load_connector_credentials(session, binding, actor_id=owner.id, background=True)

    assert result["personal_access_token"] == "private-token"


@pytest.mark.parametrize("actor", [None, "other-user"])
def test_unattended_work_for_anyone_else_never_reaches_a_personal_login(connection, actor):
    session, _, _, binding, _ = connection
    with pytest.raises(HTTPException) as error:
        load_connector_credentials(session, binding, actor_id=actor, background=True)
    assert error.value.status_code == 403


def test_a_shared_login_still_needs_its_switch_for_the_owners_unattended_work(connection):
    session, owner, account, binding, _ = connection
    account.audience = "projects"
    account.project_ids = [str(binding.project_id)]
    with pytest.raises(HTTPException):
        load_connector_credentials(session, binding, actor_id=owner.id, background=True)


def test_organization_policy_revokes_write_use_without_reconnecting(connection):
    session, owner, account, binding, rows = connection
    tenant = Tenant(
        name="Test", slug="test", settings_json={"connector_policy": {"allow_writes": False}}
    )
    rows[(Tenant, tenant.id)] = tenant
    account.tenant_id = binding.tenant_id = owner.tenant_id = tenant.id
    account.allowed_actions = ["read", "gmail.send"]
    load_connector_credentials(session, binding, actor_id=owner.id)
    with pytest.raises(HTTPException):
        load_connector_credentials(session, binding, actor_id=owner.id, action="gmail.send")


def test_existing_project_credentials_are_preserved(connection):
    session, _, _, binding, _ = connection
    binding.account_id = None
    binding.credentials_encrypted = encrypt_credentials({"api_key": "existing"})
    assert load_connector_credentials(session, binding) == {"api_key": "existing"}


@pytest.mark.parametrize("kind", ["rate_limited", "upstream_5xx", "network", "unknown"])
def test_a_connection_in_error_from_retryable_failures_still_syncs(connection, kind):
    # Repeated rate limits put the connection in error, but its sign-in is
    # fine: the pipeline's next sync must run so a success can restore it.
    session, owner, _, binding, _ = connection
    binding.status = "error"
    binding.last_error_kind = kind
    result = load_connector_credentials(session, binding, actor_id=owner.id)
    assert result["personal_access_token"] == "private-token"


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        ("error", "permission_drift"),
        ("error", "auth_revoked"),
        ("error", "config_invalid"),
        ("error", None),
        ("disconnected", None),
    ],
)
def test_a_connection_held_by_an_unretryable_error_releases_nothing(connection, status, kind):
    session, owner, _, binding, _ = connection
    binding.status = status
    binding.last_error_kind = kind
    with pytest.raises(HTTPException) as error:
        load_connector_credentials(session, binding, actor_id=owner.id)
    assert error.value.status_code == 403
